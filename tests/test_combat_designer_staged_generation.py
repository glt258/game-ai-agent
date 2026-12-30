from __future__ import annotations

import base64
import copy
import hashlib
import json
import os
import site
import sqlite3
import subprocess
import sys
import threading
import time
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from test_combat_designer_v2 import _world_root
from test_combat_skillkit_compact_generation import (
    _concept_v2,
    _mechanics_v2,
    _numeric,
)
from test_combat_skillkit_stage_b_normalization import _stage_b_payload_with_grammar_drift

from agents.errors import ModelTimeoutError
from agents.live_llm import LiveLLMAdapter
from agents.models import ModelUsage
from agents.provider_profiles import (
    DEEPSEEK_OFFICIAL_MODEL_ID,
    DEEPSEEK_OFFICIAL_PROVIDER_ID,
    DEEPSEEK_STAGE_B_EXPERIMENT_OPERATION,
    DEEPSEEK_V4_PRO_MODEL_ID,
    ProviderRoute,
    resolve_provider_profile,
)
from agents.provider_protocol import ProviderClientError, ProviderCompletion
from character_intelligence.combat_skillkit_creative_ir import (
    CANON_STANDARD_GROWTH_CURVE_ID,
    COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2,
    COMBAT_AUTHORING_SKILL_INTENT_IR_V1,
    COMBAT_SKILLKIT_AUTHORING_IR_V1,
    COMBAT_SKILLKIT_CONCEPT_IR_V2,
    COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
    COMBAT_SKILLKIT_NUMERIC_IR_V2,
    COMBAT_SKILLKIT_SKILL_IR_V2,
    COMPACT_OUTPUT_CHARACTER_BUDGETS,
    COMPACT_OUTPUT_TOKEN_BUDGETS,
    SKILL_TIMING_INTENT_TO_MACHINE_EVENT,
    AuthoringDraftSkill,
    CombatAuthoringDraftV1,
    CombatAuthoringNumericIRV1,
    CombatSkillKitAuthoringIRV1,
    CombatSkillKitMechanicIRV2,
    CombatSkillKitNumericIRV1,
    AuthoringConstellation,
    AuthoringNumericEntry,
    CombatAuthoringNumericProposalIRV2,
    CombatNumericCalibrationChangeV1,
    CombatNumericDesignBasisV1,
    authoring_to_mechanics,
    bind_authoring_mechanic_program,
    build_numeric_targets,
    constellation_mechanic_binding_fingerprint,
    extract_authoring_draft,
    normalize_stage_b_response_v2,
)
from combat_semantics.mechanic_ir import MechanicCapabilityGapV1, MechanicProgramProposalV1
from persistence import PersistenceUnitOfWork
from persistence.errors import PersistenceWriteConflictError
from web.app import create_app
from web.errors import WebApplicationError
import web.services.combat_designer as combat_designer_module
from web.services.combat_designer import (
    CombatSkillKitDesignerApplication,
    _safe_validation_field_errors,
    _skill_mechanics_digest,
    _StagedGenerationFailure,
)
from web.services.combat_skill_references import typed_skill_references
from web.services.combat_world import LocalCombatWorldAdapter
from web.services.stage_response_artifacts import StageResponseArtifactStore

ROOT = Path(__file__).resolve().parents[1]
CHARACTER_ID = "test_striker"
BRIEF = "合成突击手：凝霜强袭开服主 C，设计完整晶裂队技能组。"
def _concept_payload() -> dict:
    return _concept_v2().model_dump(mode="json")


def _skill_payload(concept=None) -> dict:
    return _mechanics_v2().model_dump(mode="json")


def _numeric_payload(concept=None, mechanics=None) -> dict:
    concept = concept or _concept_v2()
    mechanics = mechanics or _mechanics_v2()
    return _numeric(concept, mechanics).model_dump(mode="python")


class FakeProvider:
    def __init__(self, responses: list[tuple[str, str]], *, started: threading.Event | None = None, release: threading.Event | None = None):
        self.responses = list(responses)
        self.requests: list[dict] = []
        self.started = started
        self.release = release
        self.last_integrated_context = None

    def complete(self, **request):
        self.requests.append(request)
        if len(self.requests) == 1 and self.started is not None:
            self.started.set()
            assert self.release is not None and self.release.wait(timeout=5)
        response_contract = request.get("response_contract")
        response_contract_name = getattr(response_contract, "name", None)
        if response_contract_name is None and isinstance(response_contract, dict):
            response_contract_name = response_contract.get("name")
        authoring_payload = None
        request_messages = request.get("messages")
        if isinstance(request_messages, list):
            for message in reversed(request_messages):
                if isinstance(message, dict) and isinstance(message.get("content"), str):
                    try:
                        candidate = json.loads(message["content"])
                    except json.JSONDecodeError:
                        continue
                    if isinstance(candidate, dict):
                        authoring_payload = candidate
                        break
            if not (
                isinstance(authoring_payload, dict)
                and authoring_payload.get("design_phase") in {
                    "stage_b_initial_numeric_design",
                    "stage_c_numeric_calibration",
                }
            ):
                repair_marker = '{"schema_version":"combat-skillkit-stage-repair/1.0"'
                for message in reversed(request_messages):
                    content = message.get("content") if isinstance(message, dict) else None
                    if not isinstance(content, str) or repair_marker not in content:
                        continue
                    start = content.rfind(repair_marker)
                    try:
                        repair_payload, _ = json.JSONDecoder().raw_decode(content[start:])
                    except json.JSONDecodeError:
                        continue
                    integrated_context = repair_payload.get("integrated_design_context")
                    if isinstance(integrated_context, dict):
                        authoring_payload = integrated_context
                        break
        if (
            isinstance(authoring_payload, dict)
            and authoring_payload.get("design_phase") in {
                "stage_b_initial_numeric_design",
                "stage_c_numeric_calibration",
            }
        ):
            self.last_integrated_context = copy.deepcopy(authoring_payload)
        elif (
            response_contract_name == COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2
            and isinstance(self.last_integrated_context, dict)
        ):
            authoring_payload = copy.deepcopy(self.last_integrated_context)
        text, finish_reason = self.responses.pop(0)
        if response_contract_name == COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2:
            try:
                queued_payload = json.loads(text)
            except json.JSONDecodeError:
                queued_payload = None
            if (
                isinstance(authoring_payload, dict)
                and authoring_payload.get("design_phase") == "stage_b_initial_numeric_design"
                and isinstance(queued_payload, dict)
                and queued_payload.get("schema_version") != COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2
            ):
                # Old three-stage fixtures place their numeric result in the slot
                # now occupied by Stage B's initial-value proposal. Keep it queued
                # for Stage C and use the same numbers as the initial baseline.
                self.responses.insert(0, (text, finish_reason))
                text = json.dumps(_fake_integrated_numeric_proposal(authoring_payload, queued_payload), ensure_ascii=False)
            elif (
                isinstance(authoring_payload, dict)
                and authoring_payload.get("design_phase") == "stage_c_numeric_calibration"
                and isinstance(queued_payload, dict)
                and queued_payload.get("schema_version") != COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2
            ):
                text = json.dumps(_fake_integrated_numeric_proposal(authoring_payload, queued_payload), ensure_ascii=False)
        if response_contract_name == COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1:
            try:
                legacy = json.loads(text)
            except json.JSONDecodeError:
                legacy = None
            if isinstance(legacy, dict) and legacy.get("schema_version") in {
                COMBAT_SKILLKIT_AUTHORING_IR_V1,
            }:
                text = json.dumps(_legacy_mechanics_as_intent(legacy), ensure_ascii=False)
        elif response_contract_name == COMBAT_AUTHORING_SKILL_INTENT_IR_V1:
            try:
                legacy = json.loads(text)
            except json.JSONDecodeError:
                legacy = None
            if isinstance(legacy, dict) and legacy.get("schema_version") == "combat_authoring_skill_ir_v1":
                converted = _legacy_mechanics_as_intent({
                    "schema_version": COMBAT_SKILLKIT_AUTHORING_IR_V1,
                    "skills": {legacy.get("slot"): legacy.get("skill")},
                    "states": [],
                    "mechanism_notes": [],
                })
                text = json.dumps({
                    "schema_version": COMBAT_AUTHORING_SKILL_INTENT_IR_V1,
                    "slot": legacy.get("slot"),
                    "skill": converted["skills"][legacy.get("slot")],
                    "state_definitions": [],
                }, ensure_ascii=False)
        return ProviderCompletion(
            text=text,
            finish_reason=finish_reason,
            usage=ModelUsage(input_tokens=1250, output_tokens=600, total_tokens=1850),
            request_id=f"fake-deepseek-{len(self.requests)}",
            http_status=200,
        )


class RetryFirstAttemptPerLogicalStageProvider(FakeProvider):
    """Replay the former two transport attempts per logical Stage A/B/C call."""

    def __init__(self, responses):
        super().__init__(responses)
        self.attempts_by_stage: dict[str, int] = {}

    def complete(self, **request):
        response_contract = request.get("response_contract")
        contract_name = getattr(response_contract, "name", "unknown")
        stage = contract_name
        for message in reversed(request.get("messages", [])):
            content = message.get("content") if isinstance(message, dict) else None
            if not isinstance(content, str):
                continue
            try:
                payload = json.loads(content)
            except json.JSONDecodeError:
                continue
            if isinstance(payload, dict) and isinstance(payload.get("design_phase"), str):
                stage = payload["design_phase"]
                break

        attempt = self.attempts_by_stage.get(stage, 0) + 1
        self.attempts_by_stage[stage] = attempt
        if attempt == 1:
            self.requests.append(request)
            raise ProviderClientError("network", retryable=True)
        return super().complete(**request)


class OneRetryableFailureProvider(FakeProvider):
    def __init__(self, responses, *, error_kind: str, http_status: int | None):
        super().__init__(responses)
        self.error_kind = error_kind
        self.http_status = http_status
        self.failed_once = False

    def complete(self, **request):
        if not self.failed_once:
            self.failed_once = True
            self.requests.append(request)
            raise ProviderClientError(
                self.error_kind,
                retryable=True,
                status_code=self.http_status,
                # Only a pre-send timeout can safely exercise automatic retry.
                # Read and unknown timeouts have separate no-replay tests.
                timeout_kind="CONNECT_TIMEOUT" if self.error_kind == "timeout" else None,
            )
        return super().complete(**request)


class StageAThenNetworkFailureProvider(FakeProvider):
    """Complete Stage A, then repeatedly fail Stage B to test resumed Run carryover."""

    def complete(self, **request):
        if not self.requests:
            return super().complete(**request)
        self.requests.append(request)
        raise ProviderClientError("network", retryable=True)


def _legacy_mechanics_as_intent(payload: dict) -> dict:
    """Adapt old local fixtures to the new Provider schema without runtime fields."""

    result = copy.deepcopy(payload)
    result["schema_version"] = COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1
    reverse_timing = {event: timing for timing, event in SKILL_TIMING_INTENT_TO_MACHINE_EVENT.items()}

    def action_to_intent(action: dict) -> dict:
        action = copy.deepcopy(action)
        machine_event = action.pop("machine_event", None)
        action["timing_intent"] = reverse_timing.get(machine_event)
        if machine_event is None:
            action["runtime_gap"] = "受控旧契约 fixture 未提供可编译触发时机。"
        reference_id = action.pop("reference_id", None)
        kind = action.get("kind")
        if isinstance(reference_id, str):
            if kind in {"resource_gain", "resource_spend"}:
                action["resource"] = {"namespace": "resource", "id": reference_id}
            elif kind in {"state_apply", "state_consume", "state_clear"}:
                action["state"] = {"namespace": "state", "id": reference_id}
        condition_state_id = action.pop("condition_state_id", None)
        if isinstance(condition_state_id, str):
            action["condition_state"] = {"namespace": "state", "id": condition_state_id}
        return action

    for skill in result.get("skills", {}).values():
        if not isinstance(skill, dict) or skill.get("status") == "NO_SKILL":
            continue
        skill["actions"] = [action_to_intent(action) for action in skill.get("actions", [])]
        for mode in skill.get("modes", []):
            if isinstance(mode, dict):
                mode["actions"] = [action_to_intent(action) for action in mode.get("actions", [])]
    states = []
    for state in result.get("states", []):
        state = copy.deepcopy(state)
        state_id = state.pop("state_id")
        expiry = state.pop("expires_on", None)
        state["state"] = {"namespace": "state", "id": state_id}
        if expiry is not None:
            state["expires_on_intent"] = reverse_timing.get(expiry, expiry)
        states.append(state)
    result["states"] = states
    return result


def _service(tmp_path, provider: FakeProvider, *, adapter: LocalCombatWorldAdapter | None = None):
    if adapter is None:
        from synthetic_combat_world import build_synthetic_combat_world
        adapter = LocalCombatWorldAdapter(root=build_synthetic_combat_world(tmp_path / "combat-world"))
        adapter.standard_skill_growth_curve = lambda _character_id=None: {
            "curve_id": CANON_STANDARD_GROWTH_CURVE_ID,
            "factors": [str(Decimal("1") + Decimal(index) / Decimal("10")) for index in range(15)],
        }
    settings = SimpleNamespace(
        route=SimpleNamespace(
            provider_id="deepseek",
            model_id="deepseek-flash",
            base_url="https://api.deepseek.com",
        ),
        api_key="test-only-secret",
    )
    model = LiveLLMAdapter(
        provider,
        provider="deepseek",
        model="deepseek-flash",
        max_retries=0,
    )
    service = CombatSkillKitDesignerApplication(
        tmp_path / "studio.sqlite3",
        world_adapter=adapter,
        live_provider_resolver=lambda: settings,
        model_factory=lambda _settings: model,
        response_artifact_store=StageResponseArtifactStore(
            tmp_path / "stage-response-artifacts",
            TestArtifactProtector(),
        ),
    )
    return service, adapter


class TestArtifactProtector:
    def protect(self, value: str) -> str:
        return "fake-dpapi:" + base64.b64encode(value.encode("utf-8")).decode("ascii")

    def unprotect(self, value: str) -> str:
        prefix = "fake-dpapi:"
        if not value.startswith(prefix):
            raise ValueError("unexpected test artifact envelope")
        return base64.b64decode(value.removeprefix(prefix)).decode("utf-8")


def _poll(client: TestClient, run_id: str) -> dict:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        result = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()
        if result["status"] not in {"QUEUED", "RUNNING"}:
            return result
        time.sleep(0.02)
    raise AssertionError("staged generation did not reach a terminal state")


def _provider_call_audits(run: dict) -> list[dict]:
    """Ignore the Run-level budget summary when asserting call-stage order."""

    return [
        audit
        for audit in run["audits"]
        if audit.get("stage") != "provider_transport_budget"
    ]


def _start(client: TestClient) -> dict:
    response = client.post(
        "/api/combat-designer/ai/generation-runs",
        json={"character_id": CHARACTER_ID, "brief": BRIEF, "scope": ["all"]},
    )
    assert response.status_code == 202, response.text
    return response.json()


def _create_v6_input_draft(service):
    prepared = service._prepare_staged_generation({
        "character_id": CHARACTER_ID,
        "brief": BRIEF,
        "scope": ["all"],
    })
    draft = CombatAuthoringDraftV1(
        run_id="existing-human-draft-run",
        character_name="合成角色",
        creative_brief=BRIEF,
        combat_identity={"element": "ice", "team_role": "main_dps"},
        skills={
            slot: AuthoringDraftSkill(
                name=f"已保存-{slot}",
                description="已保存的用户技能说明。",
                trigger="满足已保存的触发条件。",
                actions=["保留用户原有机制。"],
            )
            for slot in ("basic_attack", "passive", "e", "q", "support")
        },
        core_concept={"core_mechanic": {"rule": "保留的用户核心机制。"}},
        mechanism_notes=["保留的用户机制备注。"],
        numeric=CombatAuthoringNumericIRV1(),
    )
    with PersistenceUnitOfWork(service.database_path) as unit:
        record = unit.combat_skillkit_drafts.create(
            CHARACTER_ID,
            "combat_authoring_draft_v1",
            prepared["source_fingerprint"],
            draft.model_dump(mode="json"),
        )
    return record


def _create_running_transport_budget_run(service, run_id: str):
    prepared = service._prepare_staged_generation({
        "character_id": CHARACTER_ID,
        "brief": BRIEF,
        "scope": ["all"],
    })
    with PersistenceUnitOfWork(service.database_path) as unit:
        run = unit.combat_skillkit_generation_runs.create(
            run_id,
            character_id=CHARACTER_ID,
            source_fingerprint=prepared["source_fingerprint"],
            brief=BRIEF,
            character_context=prepared["character_context"],
            provider="deepseek_official",
            model="deepseek-flash",
            scope=["all"],
            base_kit=prepared["current_kit"],
            pipeline_version=6,
        )
        stage_status = dict(run.stage_status)
        stage_status["core_concept"] = "RUNNING"
        unit.combat_skillkit_generation_runs.update(
            run_id,
            expected_revision=run.revision,
            status="RUNNING",
            current_stage="core_concept",
            stage_status=stage_status,
        )


def _start_v6(
    client: TestClient,
    draft_id: str,
    draft_revision: int,
    *,
    authoring_bridge: dict | None = None,
) -> dict:
    response = client.post(
        "/api/combat-designer/ai/generation-runs",
        json={
            "character_id": CHARACTER_ID,
            "brief": BRIEF,
            "scope": ["all"],
            "workflow_mode": "product_workbench_vnext",
            "generation_contract": "combat_designer_v6_unified",
            "authoring_draft_id": draft_id,
            "authoring_draft_revision": draft_revision,
            **({"authoring_bridge": authoring_bridge} if authoring_bridge is not None else {}),
        },
    )
    assert response.status_code == 202, response.text
    return response.json()


def _draft_content_fingerprint(payload: dict) -> str:
    encoded = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def test_generation_run_returns_its_saved_base_only_when_a_candidate_exists(tmp_path) -> None:
    service, _ = _service(tmp_path, FakeProvider([]))
    prepared = service._prepare_staged_generation({
        "character_id": CHARACTER_ID,
        "brief": BRIEF,
        "scope": ["all"],
    })
    base_kit = copy.deepcopy(prepared["current_kit"])
    base_kit["_numeric_growth_curve_snapshot"] = {"curve_id": "internal-test-only"}
    run_id = "review-base-snapshot"

    with PersistenceUnitOfWork(service.database_path) as unit:
        run = unit.combat_skillkit_generation_runs.create(
            run_id,
            character_id=CHARACTER_ID,
            source_fingerprint=prepared["source_fingerprint"],
            brief=BRIEF,
            character_context=prepared["character_context"],
            provider="deepseek",
            model="deepseek-flash",
            scope=["all"],
            base_kit=base_kit,
            pipeline_version=4,
        )
        unit.combat_skillkit_generation_runs.update(
            run_id,
            expected_revision=run.revision,
            status="SUCCEEDED",
            current_stage="human_review",
            final_kit=prepared["current_kit"],
        )

    result = service.get_ai_generation_run(run_id)

    assert result["generation_base_kit"]["character_id"] == CHARACTER_ID
    assert result["generation_base_kit"]["source_fingerprint"] == prepared["source_fingerprint"]
    assert "_numeric_growth_curve_snapshot" not in result["generation_base_kit"]


def _three_stage_responses(concept=None, mechanics=None, numeric=None) -> list[tuple[str, str]]:
    concept = concept or _concept_v2()
    mechanics = mechanics or _mechanics_v2()
    numeric = numeric or _numeric(concept, mechanics)
    return [
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(mechanics.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(numeric.model_dump(mode="python"), ensure_ascii=False, default=float), "stop"),
    ]


def _integrated_numeric_proposal(
    concept,
    mechanics,
    *,
    balance_adjustment: Decimal = Decimal("0"),
    mechanism_adjustment: Decimal = Decimal("0"),
) -> CombatAuthoringNumericProposalIRV2:
    """Build a target-bound fake proposal for the integrated B/C regression."""

    numeric = _numeric(concept, mechanics)
    targets = build_numeric_targets(concept, mechanics)
    entries = []
    rationales = []
    adjusted_target_id = None
    mechanism_target_id = None
    for target in targets:
        value = numeric.values[target.key]
        adjustment = Decimal("0")
        if target.growth_scaled and balance_adjustment and adjusted_target_id is None:
            adjustment = balance_adjustment
            adjusted_target_id = target.key
        elif not target.growth_scaled and mechanism_adjustment and mechanism_target_id is None:
            adjustment = mechanism_adjustment
            mechanism_target_id = target.key
        value += adjustment
        entries.append(AuthoringNumericEntry(
            authoring_id=target.key,
            target_id=target.key,
            label=target.purpose,
            unit=target.unit,
            value=value,
        ))
        rationales.append({
            "authoring_id": target.key,
            "purpose": target.purpose,
            "role_fit": "合成测试：对应当前技能作用。",
            "relative_strength": "合成测试：保持目标之间的相对强度。",
            "growth_basis": "合成测试：使用当前成长契约。",
            "rotation_impact": "合成测试：不改变技能循环。",
            "balance_risk": "合成测试：留待人工审核。",
        })
    constellations = []
    for item in numeric.constellations:
        constellation = AuthoringConstellation(
            id=item.id,
            name=item.name,
            effect="" if item.id == "C3" else item.effect,
            q_mode_overrides=item.q_mode_overrides,
            target_reassignment_on_invalidation=False,
            axis_followup=item.axis_followup,
            mechanic_modifiers=item.mechanic_modifiers,
        )
        binding = constellation_mechanic_binding_fingerprint(constellation)
        if binding is not None:
            constellation = constellation.model_copy(update={"mechanic_binding_fingerprint": binding})
        constellations.append(constellation)
    return CombatAuthoringNumericProposalIRV2(
        values=entries,
        constellations=constellations,
        design_basis=CombatNumericDesignBasisV1(
            summary="合成数值设计。",
            role_assessment="合成角色定位。",
            relative_strength_assessment="合成队伍强度判断。",
            resource_loop_assessment="合成资源循环判断。",
            output_contribution_assessment="合成技能输出判断。",
            growth_assessment="合成成长判断。",
            constellation_assessment="合成命座判断。",
            parameter_rationales=rationales,
            calibration_changes=(
                [CombatNumericCalibrationChangeV1(
                    target_id=adjusted_target_id,
                    before=numeric.values[adjusted_target_id],
                    after=numeric.values[adjusted_target_id] + balance_adjustment,
                    reason="合成校准：调整伤害目标的相对输出。",
                    affected_design="当前伤害目标。",
                    mechanism_impact="NONE",
                )]
                if adjusted_target_id is not None and balance_adjustment
                else []
            ),
        ),
    )


def _fake_integrated_numeric_proposal(
    request_payload: dict,
    numeric_payload: dict | None,
) -> dict:
    """Adapt legacy numeric fixtures to the new target-bound Fake Provider flow."""

    phase = request_payload.get("design_phase")
    targets = request_payload.get("numeric_targets")
    if not isinstance(targets, list):
        raise AssertionError("Integrated Fake Provider requires a numeric target directory.")
    is_calibration = phase == "stage_c_numeric_calibration"
    initial = request_payload.get("initial_numeric_design") if is_calibration else None
    initial_values = {
        item.get("target_id"): item
        for item in initial.get("values", [])
        if isinstance(item, dict) and isinstance(item.get("target_id"), str)
    } if isinstance(initial, dict) and isinstance(initial.get("values"), list) else {}
    raw_values = numeric_payload.get("values") if isinstance(numeric_payload, dict) else None
    raw_values = raw_values if isinstance(raw_values, dict) else {}
    entries = []
    rationales = []
    calibration_changes = []

    def default_value(unit: str) -> str:
        return "2" if unit == "charges" else "30" if unit == "resource_units" else "10" if unit == "seconds" else "100"

    def expanded_levels(value: str, curve: dict) -> list[str] | None:
        anchors = curve.get("anchors")
        if not isinstance(anchors, list):
            return None
        try:
            factors = {1: Decimal("1")}
            factors.update({int(item["level"]): Decimal(str(item["factor"])) for item in anchors})
        except (KeyError, TypeError, ValueError, ArithmeticError):
            return ["invalid-growth-value"]
        if not all(level in factors for level in (6, 12, 15)):
            return None
        ordered = [(1, factors[1]), (6, factors[6]), (12, factors[12]), (15, factors[15])]
        base_value = Decimal(value)
        output = []
        for level in range(1, 16):
            left, right = next(
                ((left, right) for left, right in zip(ordered, ordered[1:]) if left[0] <= level <= right[0]),
                (ordered[-1], ordered[-1]),
            )
            span = right[0] - left[0]
            factor = left[1] if span == 0 else left[1] + (right[1] - left[1]) * Decimal(level - left[0]) / Decimal(span)
            output.append(str(base_value * factor))
        return output

    growth_overrides = (
        numeric_payload.get("growth_curve_overrides", [])
        if isinstance(numeric_payload, dict) else []
    )
    growth_by_target = {
        target_id: curve
        for curve in growth_overrides if isinstance(curve, dict)
        for target_id in curve.get("target_ids", [])
        if isinstance(target_id, str)
    } if isinstance(growth_overrides, list) else {}

    for target in targets:
        if not isinstance(target, dict) or not isinstance(target.get("key"), str):
            raise AssertionError("Integrated Fake Provider received an invalid target.")
        target_id = target["key"]
        unit = target.get("unit") if isinstance(target.get("unit"), str) else "flat"
        baseline_entry = initial_values.get(target_id)
        raw_value = raw_values.get(target_id)
        if raw_value is None:
            if is_calibration:
                # Preserve the omission so the production exact-target validator
                # can report the missing numeric target.
                continue
            raw_value = default_value(unit)
        value = str(raw_value)
        entry = {
            "authoring_id": target_id,
            "target_id": target_id,
            "target_fingerprint": baseline_entry.get("target_fingerprint") if baseline_entry else None,
            "label": str(target.get("purpose", target_id))[:120],
            "value": value,
            "unit": unit,
        }
        if is_calibration and target_id in growth_by_target:
            levels = expanded_levels(value, growth_by_target[target_id])
            if levels is not None:
                entry["level_values"] = levels
        entries.append(entry)
        rationales.append({
            "authoring_id": target_id,
            "purpose": str(target.get("purpose", target_id))[:320],
            "role_fit": "合成 Provider：对应本目标所在的技能机制。",
            "relative_strength": "合成 Provider：依据当前技能组保持相对强度。",
            "growth_basis": "合成 Provider：沿用当前成长规则。",
            "rotation_impact": "合成 Provider：未改变操作循环。",
            "balance_risk": "合成 Provider：供人工审核。",
        })
        if is_calibration and baseline_entry and value != str(baseline_entry.get("value")):
            if target.get("calibration_role") == "BALANCE":
                calibration_changes.append({
                    "target_id": target_id,
                    "before": str(baseline_entry.get("value")),
                    "after": value,
                    "reason": "合成 Provider：维持原机制并校准平衡参数。",
                    "affected_design": str(target.get("purpose", target_id))[:320],
                    "mechanism_impact": "NONE",
                })

    fallback_numeric = _numeric(_concept_v2(), _mechanics_v2()).model_dump(mode="json")
    raw_constellations = numeric_payload.get("constellations") if isinstance(numeric_payload, dict) else None
    constellations = []
    if not isinstance(raw_constellations, list):
        raw_constellations = fallback_numeric["constellations"]
    for item in raw_constellations:
        if not isinstance(item, dict):
            continue
        constellation_payload = {key: copy.deepcopy(item[key]) for key in (
            "id", "name", "effect", "q_mode_overrides", "target_reassignment_on_invalidation",
            "axis_followup", "mechanic_modifiers", "mechanic_binding_fingerprint",
        ) if key in item}
        if constellation_payload.get("id") == "C3":
            constellation_payload["effect"] = ""
        constellation = AuthoringConstellation.model_validate(constellation_payload)
        binding = constellation_mechanic_binding_fingerprint(constellation)
        if binding is not None:
            constellation_payload["mechanic_binding_fingerprint"] = binding
        constellations.append(constellation_payload)
    if is_calibration and isinstance(initial, dict) and isinstance(initial.get("constellations"), list):
        constellations = copy.deepcopy(initial["constellations"])

    return {
        "schema_version": COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2,
        "values": entries,
        "constellations": constellations,
        "rotations": [],
        "design_basis": {
            "summary": "合成 Provider 数值设计。",
            "role_assessment": "合成角色定位。",
            "relative_strength_assessment": "合成强度判断。",
            "resource_loop_assessment": "合成资源循环判断。",
            "output_contribution_assessment": "合成输出判断。",
            "growth_assessment": "合成成长判断。",
            "constellation_assessment": "合成命座判断。",
            "parameter_rationales": rationales,
            "calibration_changes": calibration_changes,
            "mechanism_adjustment_suggestions": [],
        },
    }


def _authoring_ir_v1_payload(*, r_status: str = "NO_SKILL") -> dict:
    mechanics = _mechanics_v2().model_dump(mode="json")
    payload = {
        "schema_version": COMBAT_SKILLKIT_AUTHORING_IR_V1,
        "skills": mechanics["skills"],
        "states": mechanics["states"],
        "mechanism_notes": [],
    }
    if r_status == "NO_SKILL":
        payload["skills"]["r"] = {"status": "NO_SKILL"}
    elif r_status == "DEFINED":
        payload["skills"]["r"] = copy.deepcopy(payload["skills"]["q"])
        payload["skills"]["r"]["name"] = "合成测试 R"
    else:
        raise ValueError(f"Unsupported test R status: {r_status}")
    return payload


def _seed_failed_stage_b_run(
    service: CombatSkillKitDesignerApplication,
    run_id: str,
    response: dict,
    *,
    save_artifact: bool,
    save_draft: bool,
) -> tuple[dict, dict, str | None]:
    prepared = service._prepare_staged_generation({
        "character_id": CHARACTER_ID,
        "brief": BRIEF,
        "scope": ["all"],
    })
    core = _concept_v2().model_dump(mode="json")
    with PersistenceUnitOfWork(service.database_path) as unit:
        run = unit.combat_skillkit_generation_runs.create(
            run_id,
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
        artifact_id = None
        if save_artifact:
            assert service.response_artifact_store is not None
            artifact = service.response_artifact_store.save(
                run_id=run_id,
                stage="skill_mechanics",
                response_contract=COMBAT_SKILLKIT_AUTHORING_IR_V1,
                structured_output=response,
                truncated=False,
                finish_reason="stop",
            )
            artifact_id = artifact.artifact_id
        stage_status = dict(run.stage_status)
        stage_status.update({"core_concept": "SUCCEEDED", "skill_mechanics": "FAILED"})
        audits = [
            {
                "stage": "core_concept",
                "outcome": "SUCCEEDED",
                "attempt_id": f"{run_id}-core",
                "attempt_kind": "INITIAL_GENERATION",
                "attempt_index": 1,
                "attempt_state": "COMPLETED",
                "provider_call_status": "RESPONSE_RECEIVED",
                "response_contract": COMBAT_SKILLKIT_CONCEPT_IR_V2,
            },
            {
                "stage": "skill_mechanics",
                "outcome": "FAILED",
                "attempt_id": f"{run_id}-skill",
                "attempt_kind": "INITIAL_GENERATION",
                "attempt_index": 1,
                "attempt_state": "COMPLETED",
                "provider_call_status": "RESPONSE_RECEIVED",
                "response_contract": COMBAT_SKILLKIT_AUTHORING_IR_V1,
            },
        ]
        details = {"response_contract": COMBAT_SKILLKIT_AUTHORING_IR_V1}
        if artifact_id is not None:
            details.update({
                "diagnostic_artifact_id": artifact_id,
                "diagnostic_artifact_status": "AVAILABLE",
                "diagnostic_artifact_stage": "skill_mechanics",
                "diagnostic_artifact_truncated": False,
            })
        updated = unit.combat_skillkit_generation_runs.update(
            run_id,
            expected_revision=run.revision,
            status="FAILED",
            current_stage="skill_mechanics",
            stage_status=stage_status,
            core_proposal=core,
            audits=audits,
            error={
                "code": "COMBAT_SKILLKIT_SKILL_IR_INVALID",
                "stage": "skill_mechanics",
                "reason_code": "STAGE_RESPONSE_SCHEMA_INVALID",
                "message": "synthetic saved Stage B failure",
                "details": details,
            },
        )
        assert updated.core_proposal == core
        if save_draft:
            draft = extract_authoring_draft(
                response,
                run_id,
                source_artifact_id=artifact_id,
                core_concept=core,
                base_kit=prepared["current_kit"],
            )
            draft.creative_brief = BRIEF
            if "q" in draft.skills:
                draft.skills["q"].description = "受控测试中已保存的 Q 编辑。"
            unit.combat_skillkit_drafts.create(
                CHARACTER_ID,
                draft.schema_version,
                prepared["source_fingerprint"],
                draft.model_dump(mode="json"),
            )
    return prepared, core, artifact_id


def _pad_mechanics(mechanics: CombatSkillKitMechanicIRV2, *, add_actions: int = 0) -> CombatSkillKitMechanicIRV2:
    payload = mechanics.model_dump(mode="python")
    for slot, skill in payload["skills"].items():
        if skill["status"] != "DEFINED":
            continue
        skill["description"] = (f"{skill['name']}说明。" + "霜" * 100)[:120]
        skill["trigger"] = ("技能触发条件" + "合法" * 28)[:64]
        for action in skill["actions"]:
            action["trigger_text"] = ("有效动作触发" + "窗口" * 24)[:64]
            action["detail"] = ("该动作只结算一次。" + "机制" * 30)[:64]
        for mode in skill["modes"]:
            mode["condition"] = ("该模式适用于明确的输入窗口。" + "窗口" * 24)[:80]
            for action in mode["actions"]:
                action["trigger_text"] = ("有效动作触发" + "窗口" * 24)[:64]
                action["detail"] = ("该动作只结算一次。" + "机制" * 30)[:64]
    slots = ("basic_attack", "passive", "support", "q")
    for index in range(add_actions):
        for slot in slots:
            skill = payload["skills"][slot]
            if len(skill["actions"]) < 4:
                skill["actions"].append({
                    "kind": "trigger",
                    "machine_event": None,
                    "trigger_text": f"stress_{index}_" + "触发" * 20,
                    "target": "team",
                    "detail": "压力测试额外的有边界机制行。" + "文本" * 15,
                })
                break
    return CombatSkillKitMechanicIRV2.model_validate(payload)


def test_integrated_skill_numeric_pipeline_uses_four_compact_stages(tmp_path) -> None:
    before = (__import__("along_street_resources").data_resource("characters", "characters.yaml")).read_bytes()
    concept = _concept_v2()
    mechanics = _mechanics_v2()
    numeric = _numeric(concept, mechanics)
    provider = FakeProvider(_three_stage_responses(concept, mechanics, numeric))
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        accepted = _start(client)
        result = _poll(client, accepted["run_id"])

    assert result["status"] == "SUCCEEDED", json.dumps(result.get("error"), ensure_ascii=False, indent=2)
    assert result["pipeline_version"] == 5
    assert result["stage_status"] == {
        "core_concept": "SUCCEEDED",
        "skill_mechanics": "SUCCEEDED",
        "initial_numeric_design": "SUCCEEDED",
        "numeric_constellations": "SUCCEEDED",
        "compile": "SUCCEEDED",
        "mechanism_validation": "NOT_RUN",
        "human_review": "REVIEW_REQUIRED",
    }
    assert result["current_stage"] == "human_review"
    assert result["final_kit"]["display_name"] == "合成突击手"
    assert result["final_kit"]["combat_identity"] == {
        "element": "frost", "combat_profession": "assault", "team_role": "main_dps"
    }
    assert all(result["final_kit"]["skills"][slot]["status"] == "DEFINED" for slot in ("basic_attack", "passive", "e", "q", "support"))
    assert result["final_kit"]["skills"]["r"]["status"] == "NO_SKILL"
    assert len(result["final_kit"]["constellations"]) == 6
    assert all(
        len(curve) == 15
        for skill in result["final_kit"]["skills"].values()
        for curve in skill["level_scaling"].values()
    )
    call_audits = _provider_call_audits(result)
    assert call_audits[0]["response_contract"] == COMBAT_SKILLKIT_CONCEPT_IR_V2
    assert call_audits[1]["response_contract"] == COMBAT_SKILLKIT_SKILL_IR_V2
    assert call_audits[2]["response_contract"] == COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2
    assert call_audits[3]["response_contract"] == COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2
    assert [request["max_output_tokens"] for request in provider.requests] == [3072, 8192, 8192, 8192]
    assert provider.requests[1]["response_contract"].name == COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1
    first_request = json.dumps(provider.requests[0]["messages"], ensure_ascii=False)
    second_request = json.dumps(provider.requests[1]["messages"], ensure_ascii=False)
    third_request = json.dumps(provider.requests[2]["messages"], ensure_ascii=False)
    fourth_request = json.dumps(provider.requests[3]["messages"], ensure_ascii=False)
    full_fourth_request = json.dumps(provider.requests[3], ensure_ascii=False)
    assert "严禁输出 machine_event 或通用 reference_id" in second_request
    assert "timing_intent" in second_request
    assert "mechanism_notes" in second_request
    assert "合成突击手：凝霜强袭开服主 C" in first_request
    stage_b_payload = json.loads(provider.requests[1]["messages"][-1]["content"])
    assert stage_b_payload["character_creative_context"]["sources"]["user_requirement"]["content"] == BRIEF
    assert "合成突击手：凝霜强袭开服主 C" in third_request
    assert "合成突击手：凝霜强袭开服主 C" in fourth_request
    assert "character_context_summary" not in second_request
    assert "character_context_summary" not in third_request
    assert "canon_level_scale_v1" in full_fourth_request
    assert '"growth_curve_id": "CUSTOM_CURVE_REQUIRED"' not in full_fourth_request
    assert "level_values" in full_fourth_request
    for target_id in numeric.values:
        assert target_id in json.dumps(provider.requests[2], ensure_ascii=False)
    assert "skills" not in result["core_proposal"]
    assert result["core_proposal"] == concept.model_dump(mode="json")
    assert result["skill_proposal"] == mechanics.model_dump(mode="json")
    assert "growth_factors" not in result["numeric_proposal"]
    assert "growth_anchors" not in result["numeric_proposal"]
    assert result["integrated_numeric_design"]["status"] == "CALIBRATED"
    assert result["integrated_numeric_design"]["initial"]["source_stage"] == "stage_b"
    assert result["integrated_numeric_design"]["calibrated"]["source_stage"] == "stage_c"
    assert result["max_provider_calls"] == 6
    assert len(provider.requests) == 4
    assert (__import__("along_street_resources").data_resource("characters", "characters.yaml")).read_bytes() == before


def test_v5_full_pipeline_jointly_designs_then_calibrates_numeric_targets(tmp_path) -> None:
    concept = _concept_v2()
    mechanics = _mechanics_v2()
    initial = _integrated_numeric_proposal(concept, mechanics)
    calibrated = _integrated_numeric_proposal(
        concept,
        mechanics,
        balance_adjustment=Decimal("10"),
    )
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(mechanics.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(initial.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(calibrated.model_dump(mode="json"), ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    app = create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)

    with TestClient(app) as client:
        accepted = _start(client)
        result = _poll(client, accepted["run_id"])
        reloaded = client.get(f"/api/combat-designer/ai/generation-runs/{accepted['run_id']}").json()

    assert result["status"] == "SUCCEEDED", json.dumps(result.get("error"), ensure_ascii=False)
    assert result["pipeline_version"] == 5
    assert len(provider.requests) == 4
    assert [request["response_contract"].name for request in provider.requests] == [
        COMBAT_SKILLKIT_CONCEPT_IR_V2,
        COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
        COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2,
        COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2,
    ]
    initial_payload = json.loads(provider.requests[2]["messages"][-1]["content"])
    calibration_payload = json.loads(provider.requests[3]["messages"][-1]["content"])
    assert initial_payload["design_phase"] == "stage_b_initial_numeric_design"
    assert calibration_payload["design_phase"] == "stage_c_numeric_calibration"
    assert calibration_payload["initial_numeric_design"]["values"]
    assert calibration_payload["mechanic_fingerprint"] == initial_payload["mechanic_fingerprint"]
    assert calibration_payload["numeric_target_directory_fingerprint"] == initial_payload["numeric_target_directory_fingerprint"]
    integrated = reloaded["integrated_numeric_design"]
    assert integrated["status"] == "CALIBRATED"
    assert integrated["initial"]["source_stage"] == "stage_b"
    assert integrated["calibrated"]["source_stage"] == "stage_c"
    change = integrated["calibration_changes"][0]
    assert change["before"] != change["after"]
    assert change["reason"]
    assert change["affected_design"]
    assert result["numeric_proposal"]["values"][change["target_id"]] == change["after"]
    assert result["final_kit"]["skills"]
    assert reloaded["skill_proposal"] == result["skill_proposal"]


def test_v6_unified_run_reuses_integrated_design_and_never_writes_the_input_draft(tmp_path) -> None:
    concept = _concept_v2()
    mechanics = _mechanics_v2()
    initial = _integrated_numeric_proposal(concept, mechanics)
    calibrated = _integrated_numeric_proposal(
        concept,
        mechanics,
        balance_adjustment=Decimal("10"),
    )
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(mechanics.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(initial.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(calibrated.model_dump(mode="json"), ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    draft_record = _create_v6_input_draft(service)
    before_revision = draft_record.revision
    before_payload_hash = _draft_content_fingerprint(draft_record.payload)
    app = create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)

    with TestClient(app) as client:
        budget_status = client.get("/api/combat-designer/provider-budget").json()
        accepted = _start_v6(client, draft_record.draft_id, draft_record.revision)
        result = _poll(client, accepted["run_id"])
        reloaded = client.get(
            f"/api/combat-designer/ai/generation-runs/{accepted['run_id']}"
        ).json()
        linked_draft = client.get(
            f"/api/combat-designer/ai/generation-runs/{accepted['run_id']}/authoring-draft"
        ).json()

    assert accepted["pipeline_version"] == 6
    assert accepted["generation_contract"] == "combat_designer_v6_unified"
    assert accepted["workflow_mode"] == "product_workbench_vnext"
    assert result["status"] == "SUCCEEDED", json.dumps(result.get("error"), ensure_ascii=False)
    assert result["generation_contract"] == "combat_designer_v6_unified"
    assert result["input_authoring_draft"] == {
        "draft_id": draft_record.draft_id,
        "revision": before_revision,
    }
    assert result["stage_status"]["core_concept"] == "SUCCEEDED"
    assert result["stage_status"]["skill_mechanics"] == "SUCCEEDED"
    assert result["stage_status"]["initial_numeric_design"] == "SUCCEEDED"
    assert result["stage_status"]["numeric_constellations"] == "SUCCEEDED"
    assert len(result["integrated_numeric_design"]["initial"]["proposal"]["constellations"]) == 6
    assert result["integrated_numeric_design"]["status"] == "CALIBRATED"
    assert result["integrated_numeric_design"]["calibration_changes"]
    assert len(provider.requests) == 4
    assert budget_status["guard_enabled"] is True
    assert budget_status["max_transport_attempts"] == 6
    assert result["provider_transport_budget"]["used"] == 4
    assert result["provider_transport_budget"]["remaining"] == 2
    assert result["provider_transport_budget"]["dispatched"] == 4
    assert result["provider_transport_budget"]["responses_received"] == 4
    assert result["provider_transport_budget"]["blocked"] == 0
    assert json.loads(provider.requests[2]["messages"][-1]["content"])["design_phase"] == "stage_b_initial_numeric_design"
    calibration_context = json.loads(provider.requests[3]["messages"][-1]["content"])
    assert calibration_context["design_phase"] == "stage_c_numeric_calibration"
    assert calibration_context["initial_numeric_design"]["values"]
    target_ids = {item["key"] for item in calibration_context["numeric_targets"]}
    assert all(
        item["target_id"] in target_ids
        for item in result["integrated_numeric_design"]["initial"]["proposal"]["values"]
    )
    assert linked_draft is None

    with PersistenceUnitOfWork(service.database_path) as unit:
        after = unit.combat_skillkit_drafts.get(draft_record.draft_id)
        authoring_drafts = [
            item for item in unit.combat_skillkit_drafts.list_for_character(CHARACTER_ID)
            if item.schema_version == "combat_authoring_draft_v1"
        ]
    assert after.revision == before_revision
    assert _draft_content_fingerprint(after.payload) == before_payload_hash
    assert len(authoring_drafts) == 1
    assert authoring_drafts[0].payload["run_id"] == "existing-human-draft-run"
    assert reloaded["final_kit"] == result["final_kit"]


@pytest.mark.parametrize("has_r", [False, True])
def test_full_kit_is_ready_for_review_and_reopens_with_its_numbers(tmp_path, has_r) -> None:
    """A full request must finish without editing the input Draft or asking for a second generation."""
    concept = _concept_v2()
    mechanics = _mechanics_v2(has_r=has_r)
    initial = _integrated_numeric_proposal(concept, mechanics)
    calibrated = _integrated_numeric_proposal(concept, mechanics, balance_adjustment=Decimal("10"))
    # Keep one explicit nonstandard curve alongside the implicit standard targets.
    curve_target = next(target.key for target in build_numeric_targets(concept, mechanics) if target.growth_scaled)
    for proposal in (initial, calibrated):
        entry = next(item for item in proposal.values if item.target_id == curve_target)
        entry.level_values = [entry.value * (1 + Decimal(level) / 20) for level in range(15)]
    expected_curve = entry.level_values
    provider = FakeProvider([
        (json.dumps(stage.model_dump(mode="json")), "stop")
        for stage in (concept, mechanics, initial, calibrated)
    ])
    service, adapter = _service(tmp_path, provider)
    source = _create_v6_input_draft(service)
    if not has_r:
        # A complete redesign can retire a previously defined R skill.
        old_payload = copy.deepcopy(source.payload)
        old_payload["r_status"] = "DEFINED"
        old_payload["skills"]["r"] = copy.deepcopy(old_payload["skills"]["q"])
        with PersistenceUnitOfWork(service.database_path) as unit:
            source = unit.combat_skillkit_drafts.update(
                source.draft_id,
                expected_revision=source.revision,
                payload=old_payload,
                source_fingerprint=source.source_fingerprint,
            )
    brief = "按新要求设计一套完整技能组和命座数值。" if has_r else BRIEF
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        start = client.post("/api/combat-designer/ai/generation-runs", json={
            "character_id": CHARACTER_ID,
            "scope": ["all"],
            "workflow_mode": "product_workbench_vnext",
            "generation_contract": "combat_designer_v6_unified",
            "authoring_draft_id": source.draft_id,
            "authoring_draft_revision": source.revision,
            "brief": brief,
        })
        assert start.status_code == 202, start.text
        run = _poll(client, start.json()["run_id"])
        assert run["status"] == "SUCCEEDED", run.get("error")
        assert run["brief"] == brief
        assert run["input_authoring_draft"] == {"draft_id": source.draft_id, "revision": source.revision}
        url = f"/api/combat-designer/ai/generation-runs/{run['run_id']}"
        review = {
            "expected_draft_revision": source.revision,
            "selection": {"mode": "FULL", "numeric_source_default": "CALIBRATED"},
        }
        preview = client.post(f"{url}/authoring-draft/candidate-impact", json=review)
        assert preview.status_code == 200, preview.text
        assert not preview.json()["blockers"]
        if brief != BRIEF:
            assert "创作要求" in preview.json()["replaces"]
        with PersistenceUnitOfWork(service.database_path) as unit:
            before = unit.combat_skillkit_drafts.get(source.draft_id)
            assert before.revision == source.revision
            assert before.payload == source.payload
        saved = client.post(f"{url}/authoring-draft/apply-candidate", json=review)
        assert saved.status_code == 200, saved.text
        reopened = client.get(f"/api/combat-designer/authoring-drafts/{source.draft_id}").json()
        assert reopened["revision"] == source.revision + 1
        assert reopened["completion_plan"]["needs_constellations"] is False
        assert reopened["completion_plan"]["needs_numeric_values"] is False, reopened["validation"]["issues"]
        draft = reopened["draft"]
        assert draft["creative_brief"] == brief
        assert draft["run_id"] == source.payload["run_id"]
        assert draft["standard_growth_curve"] == adapter.standard_skill_growth_curve(CHARACTER_ID)
        assert ("r" in draft["skills"]) is has_r
        assert set(draft["skills"]) >= {"basic_attack", "passive", "e", "q", "support"}
        c3 = next(item for item in draft["numeric"]["constellations"] if item["id"] == "C3")
        assert c3["progression_modifiers"]["skill_level_bonus"] == 3
        assert ("r" in c3["progression_modifiers"]["skill_slots"]) is has_r
        assert draft["skills"]["q"]["name"] in c3["effect"]
        values = {row["target_id"]: row for row in draft["numeric"]["values"]}
        assert [Decimal(value) for value in values[curve_target]["level_values"]] == expected_curve
        for entry in calibrated.values:
            assert Decimal(values[entry.target_id]["value"]) == entry.value
        growing = [target["key"] for target in reopened["numeric_target_catalog"]["targets"]
                   if target["growth_policy"] == "REQUIRED" and target["key"] in values]
        assert growing
        assert all(len(values[key]["level_values"]) == 15 for key in growing)
        assert client.get(url).json()["integrated_numeric_design"] == run["integrated_numeric_design"]
        assert len(provider.requests) == 4


def test_v6_transport_budget_blocks_the_seventh_attempt_in_the_old_overrun_pattern(tmp_path) -> None:
    concept = _concept_v2()
    mechanics = _mechanics_v2()
    initial = _integrated_numeric_proposal(concept, mechanics)
    calibrated = _integrated_numeric_proposal(
        concept,
        mechanics,
        balance_adjustment=Decimal("10"),
    )
    provider = RetryFirstAttemptPerLogicalStageProvider([
        (json.dumps(item.model_dump(mode="json"), ensure_ascii=False), "stop")
        for item in (concept, mechanics, initial, calibrated)
    ])
    service, adapter = _service(tmp_path, provider)
    draft_record = _create_v6_input_draft(service)
    before_hash = _draft_content_fingerprint(draft_record.payload)
    canon_kit_before = adapter.get_character(CHARACTER_ID).kit

    with TestClient(create_app(
        database_path=tmp_path / "studio.sqlite3",
        combat_designer_service=service,
    )) as client:
        started = _start_v6(client, draft_record.draft_id, draft_record.revision)
        run = _poll(client, started["run_id"])

    assert run["status"] == run["persisted_status"] == "FAILED"
    assert run["current_stage"] == "numeric_constellations"
    assert run["error"]["reason_code"] == "CALL_BUDGET_EXHAUSTED"
    assert "没有" in run["error"]["message"] or "未再发送" in run["error"]["message"]
    assert len(provider.requests) == 6
    assert len(provider.attempts_by_stage) == 3
    assert run["provider_transport_budget"]["used"] == 6
    assert run["provider_transport_budget"]["remaining"] == 0
    assert run["provider_transport_budget"]["logical_calls"] == 4
    assert run["provider_transport_budget"]["reservation_count"] == 6
    assert run["provider_transport_budget"]["blocked"] == 1
    assert run["provider_transport_budget"]["dispatched"] == 6
    assert run["provider_transport_budget"]["responses_received"] == 3
    assert run["provider_transport_budget"]["state_unknown"] == 3
    assert run["final_kit"] is None
    assert run["skill_proposal"] is not None

    with PersistenceUnitOfWork(service.database_path) as unit:
        after = unit.combat_skillkit_drafts.get(draft_record.draft_id)
        stored_run = unit.combat_skillkit_generation_runs.get(started["run_id"])
    assert after.revision == draft_record.revision
    assert _draft_content_fingerprint(after.payload) == before_hash
    assert adapter.get_character(CHARACTER_ID).kit == canon_kit_before
    assert stored_run.status == "FAILED"
    assert stored_run.error["reason_code"] == "CALL_BUDGET_EXHAUSTED"


def test_live_legacy_synchronous_generation_without_a_persisted_run_is_blocked(tmp_path) -> None:
    provider = FakeProvider([])
    service, _ = _service(tmp_path, provider)
    service.generation_mode = "live"

    with pytest.raises(WebApplicationError) as error:
        service.generate_with_ai({"scope": ["all"]})

    assert error.value.code == "COMBAT_SKILLKIT_GENERATION_RUN_REQUIRED"
    assert provider.requests == []
    with PersistenceUnitOfWork(service.database_path) as unit:
        assert unit.combat_skillkit_generation_runs.list_for_character(CHARACTER_ID) == []


def test_user_authorized_resume_uses_the_remaining_run_transport_budget(tmp_path) -> None:
    concept = _concept_v2()
    provider = StageAThenNetworkFailureProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    draft = _create_v6_input_draft(service)
    before_hash = _draft_content_fingerprint(draft.payload)

    with TestClient(create_app(
        database_path=tmp_path / "studio.sqlite3",
        combat_designer_service=service,
    )) as client:
        started = _start_v6(client, draft.draft_id, draft.revision)
        initial = _poll(client, started["run_id"])
        assert initial["status"] == "FAILED"
        assert initial["provider_transport_budget"]["used"] == 4
        assert initial["provider_transport_budget"]["remaining"] == 2

        resumed_response = client.post(
            f"/api/combat-designer/ai/generation-runs/{started['run_id']}/resume"
        )
        assert resumed_response.status_code == 202, resumed_response.text
        resumed = _poll(client, started["run_id"])

    assert resumed["status"] == resumed["persisted_status"] == "FAILED"
    assert resumed["resume_count"] == 1
    assert resumed["error"]["reason_code"] == "CALL_BUDGET_EXHAUSTED"
    assert resumed["provider_transport_budget"]["used"] == 6
    assert resumed["provider_transport_budget"]["remaining"] == 0
    assert resumed["provider_transport_budget"]["blocked"] == 1
    assert len(provider.requests) == 6
    with PersistenceUnitOfWork(service.database_path) as unit:
        after = unit.combat_skillkit_drafts.get(draft.draft_id)
        stored = unit.combat_skillkit_generation_runs.get(started["run_id"])
    assert after.revision == draft.revision
    assert _draft_content_fingerprint(after.payload) == before_hash
    assert stored.status == "FAILED"
    assert stored.resume_count == 1


@pytest.mark.parametrize("case", [
    "initial", "repair", "repair_fails", "transport_failure", "same_key", "conflicting_key",
])
def test_v6_stage_b_only_stops_after_validation_and_limits_transport(tmp_path, case) -> None:
    concept = _concept_v2()
    source_provider = FakeProvider([
        (concept.model_dump_json(), "stop"),
        ('{"skills":{}} trailing', "stop"),
    ])
    service, adapter = _service(tmp_path, source_provider)
    draft = _create_v6_input_draft(service)
    canon_kit = adapter.get_character(CHARACTER_ID).kit
    valid = _legacy_mechanics_as_intent(_authoring_ir_v1_payload())
    basic = valid["skills"]["basic_attack"]["actions"]
    basic[0]["kind_note"] = None
    basic.append({
        "kind": "damage", "unit": "percent_atk", "target": "enemy",
        "trigger_text": "分裂弹道独立命中", "timing_intent": None,
        "runtime_gap": "缺少能区分分裂弹道的命中事件。",
    })
    invalid = copy.deepcopy(valid)
    invalid["skills"]["basic_attack"]["actions"][0]["unknown_placeholder"] = None

    class RetryableTransportError(FakeProvider):
        def complete(self, **request):
            self.requests.append(request)
            raise ProviderClientError("network", retryable=True)

    if case == "transport_failure":
        provider = RetryableTransportError([])
    elif case == "initial":
        provider = FakeProvider([(json.dumps(valid), "stop")])
    elif case in {"same_key", "conflicting_key"}:
        # One provider reply has both duplicate keys and incorrect mechanism
        # summaries. A second call would indicate accidental regeneration.
        basic[1].pop("timing_intent")
        valid["skills"]["support"].update(activation_cost_mode="FREE", numeric_fields=["cooldown_seconds"])
        first = "resource_gain" if case == "same_key" else "resource_spend"
        raw = json.dumps(valid).replace(
            '"kind": "resource_gain"', f'"kind": "{first}", "kind": "resource_gain"', 1,
        )
        provider = FakeProvider([(raw, "stop")])
    else:
        repair = json.dumps(valid) if case == "repair" else json.dumps(valid) + ',"mechanic_program":null}'
        provider = FakeProvider([(json.dumps(invalid), "stop"), (repair, "stop")])

    runs_url = "/api/combat-designer/ai/generation-runs"
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        source_id = _start_v6(client, draft.draft_id, draft.revision)["run_id"]
        assert _poll(client, source_id)["status"] == "FAILED"
        with PersistenceUnitOfWork(service.database_path) as unit:
            before = unit.combat_skillkit_generation_runs.get(source_id)
        service.model_factory = lambda _settings: LiveLLMAdapter(
            provider, provider="deepseek", model="deepseek-flash", max_retries=2,
        )
        request = {
            "character_id": CHARACTER_ID,
            "brief": BRIEF,
            "scope": ["all"],
            "workflow_mode": "product_workbench_vnext",
            "generation_contract": "combat_designer_v6_unified",
            "authoring_draft_id": draft.draft_id,
            "authoring_draft_revision": draft.revision,
            "stop_after_stage": "skill_mechanics",
        }
        assert client.post(runs_url, json=request).status_code >= 400
        assert not provider.requests
        response = client.post(runs_url, json={**request, "reuse_core_from_run_id": source_id})
        assert response.status_code == 202, response.text
        run_id = response.json()["run_id"]
        result = _poll(client, run_id)
        assert client.post(f"{runs_url}/{run_id}/resume").status_code == 409
        if case in {"initial", "repair", "same_key"}:
            review = client.post(
                f"{runs_url}/{run_id}/authoring-draft/candidate-impact",
                json={"expected_draft_revision": draft.revision, "selection": {"mode": "FULL"}},
            )
            assert review.status_code == 409
            assert review.json()["error"]["code"] == "COMBAT_V6_STAGE_B_REVIEW_ONLY"
            latest = client.get(f"{runs_url}/latest", params={
                "character_id": CHARACTER_ID,
                "generation_contract": "combat_designer_v6_unified",
                "authoring_draft_id": draft.draft_id,
            }).json()
            assert latest["run_id"] == run_id and latest["candidate_recovery"]["status"] == "PENDING"

    expected_calls = 2 if case in {"repair", "repair_fails"} else 1
    assert [call["response_contract"].name for call in provider.requests] == [
        COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1
    ] * expected_calls
    assert result["provider_transport_budget"]["used"] == expected_calls
    assert result["provider_transport_budget"]["limit"] == 6
    assert result["provider_transport_budget"]["retries"] == 0
    assert result["stop_after_stage"] == "skill_mechanics"
    assert result["max_provider_calls"] == 2 and not result["resume_available"]
    assert result["run_id"] != before.run_id and result["core_proposal"] == before.core_proposal
    assert result["numeric_proposal"] is None and result["final_kit"] is None
    for later in ("initial_numeric_design", "numeric_constellations", "compile"):
        assert result["stage_status"].get(later, "NOT_STARTED") == "NOT_STARTED"
    if case in {"initial", "repair", "same_key"}:
        assert result["status"] == "SUCCEEDED", result.get("error")
        assert result["current_stage"] == "human_review"
        assert result["stage_status"]["human_review"] == "REVIEW_REQUIRED"
        skills = result["skill_proposal"]["skills"]
        assert skills["basic_attack"]["actions"][-1]["machine_event"] is None
        assert result["skill_proposal"]["mechanic_program"]["capability_gaps"]
        if case == "same_key":
            assert skills["basic_attack"]["actions"][1]["machine_event"] == "direct_hit"
            assert skills["support"]["activation_cost_mode"] == "COOLDOWN"
            assert skills["support"]["numeric_fields"] == ["cooldown_seconds"]
    else:
        assert result["status"] == "FAILED"
        assert result["skill_proposal"] is None
        if case == "repair_fails":
            details = result["error"]["details"]
            assert details["repair_failure"]["reason_code"] == "JSON_TRAILING_CONTENT"
            assert details["diagnostic_artifact_status"] == "AVAILABLE"
        if case == "conflicting_key":
            assert result["error"]["reason_code"] == "JSON_DUPLICATE_KEY"
            issue = result["failure_summary"]["affected_fields"][0]
            assert issue["field_path"] == "skills.basic_attack.actions[1].kind"
            assert "不同的值" in issue["reason"]
            assert result["failure_summary"]["next_action"]["kind"] != "OFFLINE_REPLAY"
    with PersistenceUnitOfWork(service.database_path) as unit:
        assert unit.combat_skillkit_generation_runs.get(source_id) == before
        assert unit.combat_skillkit_drafts.get(draft.draft_id) == draft
    assert adapter.get_character(CHARACTER_ID).kit == canon_kit


def test_v6_explicit_linked_run_reuses_saved_stage_a_with_own_budget(tmp_path) -> None:
    concept = _concept_v2()
    failed_provider = StageAThenNetworkFailureProvider([
        (concept.model_dump_json(), "stop"),
    ])
    service, adapter = _service(tmp_path, failed_provider)
    draft = _create_v6_input_draft(service)
    source_kit = adapter.get_character(CHARACTER_ID).kit
    mechanics = _mechanics_v2()
    valid_stages = (mechanics, _integrated_numeric_proposal(concept, mechanics))
    new_provider = FakeProvider([(stage.model_dump_json(), "stop") for stage in valid_stages])

    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        source = _start_v6(client, draft.draft_id, draft.revision)
        source_url = f"/api/combat-designer/ai/generation-runs/{source['run_id']}"
        assert _poll(client, source["run_id"])["status"] == "FAILED"
        assert client.post(f"{source_url}/resume").status_code == 202
        terminal = _poll(client, source["run_id"])
        assert terminal["provider_transport_budget"]["used"] == 6
        with PersistenceUnitOfWork(service.database_path) as unit:
            before = unit.combat_skillkit_generation_runs.get(source["run_id"])
        assert before.current_stage == "skill_mechanics"
        assert before.core_proposal == concept.model_dump(mode="json")

        service.model_factory = lambda _settings: LiveLLMAdapter(
            new_provider, provider="deepseek", model="deepseek-flash", max_retries=0,
        )
        continuation = {
            "character_id": CHARACTER_ID,
            "brief": BRIEF,
            "scope": ["all"],
            "workflow_mode": "product_workbench_vnext",
            "generation_contract": "combat_designer_v6_unified",
            "authoring_draft_id": draft.draft_id,
            "authoring_draft_revision": draft.revision,
            "reuse_core_from_run_id": before.run_id,
        }
        runs_url = "/api/combat-designer/ai/generation-runs"
        changed_brief = client.post(runs_url, json={**continuation, "brief": BRIEF + " 变更设计。"})
        assert changed_brief.status_code == 409
        assert not new_provider.requests
        response = client.post(runs_url, json=continuation)
        assert response.status_code == 202, response.text
        linked = _poll(client, response.json()["run_id"])

    assert linked["run_id"] != before.run_id
    assert linked["core_proposal"] == before.core_proposal
    assert linked["stage_status"]["core_concept"] == "SUCCEEDED"
    assert linked["stage_status"]["skill_mechanics"] == "SUCCEEDED", linked.get("error")
    assert new_provider.requests[0]["response_contract"].name == COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1
    assert all(req["response_contract"].name != COMBAT_SKILLKIT_CONCEPT_IR_V2 for req in new_provider.requests)
    assert linked["provider_transport_budget"]["used"] == len(new_provider.requests) < 6
    reuse = next(item for item in linked["audits"] if item.get("attempt_kind") == "REUSED_CORE_CONCEPT")
    assert reuse["source_run_id"] == before.run_id
    assert reuse["source_run_revision"] == before.revision
    assert reuse["provider_call_status"] == "NOT_CALLED"
    with PersistenceUnitOfWork(service.database_path) as unit:
        assert unit.combat_skillkit_generation_runs.get(before.run_id) == before
        assert unit.combat_skillkit_drafts.get(draft.draft_id) == draft
    assert adapter.get_character(CHARACTER_ID).kit == source_kit


def test_v6_v4_pro_stage_b_experiment_reuses_exact_flash_stage_a_once(tmp_path) -> None:
    concept = _concept_v2()
    source_provider = StageAThenNetworkFailureProvider([
        (concept.model_dump_json(), "stop"),
    ])
    service, adapter = _service(tmp_path, source_provider)
    draft = _create_v6_input_draft(service)
    canon_kit = adapter.get_character(CHARACTER_ID).kit

    flash_route = ProviderRoute(
        operation="skill_generation",
        provider_id=DEEPSEEK_OFFICIAL_PROVIDER_ID,
        model_id=DEEPSEEK_OFFICIAL_MODEL_ID,
        profile=resolve_provider_profile(DEEPSEEK_OFFICIAL_PROVIDER_ID, DEEPSEEK_OFFICIAL_MODEL_ID),
        source="test_flash_default",
    )
    pro_route = ProviderRoute(
        operation=DEEPSEEK_STAGE_B_EXPERIMENT_OPERATION,
        provider_id=DEEPSEEK_OFFICIAL_PROVIDER_ID,
        model_id=DEEPSEEK_V4_PRO_MODEL_ID,
        profile=resolve_provider_profile(DEEPSEEK_OFFICIAL_PROVIDER_ID, DEEPSEEK_V4_PRO_MODEL_ID),
        source="explicit_v6_stage_b_experiment",
    )
    flash_configuration = SimpleNamespace(route=flash_route, api_key="test-only-secret")
    pro_configuration = SimpleNamespace(route=pro_route, api_key="test-only-secret")
    service.live_provider_resolver = lambda: flash_configuration
    service.stage_b_experiment_provider_resolver = lambda model: pro_configuration
    active_provider = [source_provider]

    class ProTestProvider(FakeProvider):
        is_pro_test_provider = True

    def build_test_model(_configuration):
        provider = active_provider[0]
        route = pro_route if getattr(provider, "is_pro_test_provider", False) else flash_route
        return LiveLLMAdapter(
            provider,
            provider=route.provider_id,
            model=route.model_id,
            profile=route.profile,
            route=route,
            max_retries=2,
        )

    service.model_factory = build_test_model

    def failed_flash_run(client, provider: StageAThenNetworkFailureProvider) -> dict:
        active_provider[0] = provider
        started = _start_v6(client, draft.draft_id, draft.revision)
        failed = _poll(client, started["run_id"])
        assert failed["status"] == "FAILED"
        assert failed["stage_status"]["core_concept"] == "SUCCEEDED"
        assert failed["provider"] == DEEPSEEK_OFFICIAL_PROVIDER_ID
        assert failed["model"] == DEEPSEEK_OFFICIAL_MODEL_ID
        assert len(provider.requests) == 4
        assert all(request["model"] == DEEPSEEK_OFFICIAL_MODEL_ID for request in provider.requests)
        return failed

    with TestClient(create_app(
        database_path=service.database_path,
        combat_designer_service=service,
    )) as client:
        source = failed_flash_run(client, source_provider)
        comparison_provider = StageAThenNetworkFailureProvider([
            (concept.model_dump_json(), "stop"),
        ])
        comparison = failed_flash_run(client, comparison_provider)
        assert source["core_proposal"] == comparison["core_proposal"] == concept.model_dump(mode="json")
        with PersistenceUnitOfWork(service.database_path) as unit:
            source_before = unit.combat_skillkit_generation_runs.get(source["run_id"])
            comparison_before = unit.combat_skillkit_generation_runs.get(comparison["run_id"])
            draft_before = unit.combat_skillkit_drafts.get(draft.draft_id)

        invalid_model_request = {
            "character_id": CHARACTER_ID,
            "brief": BRIEF,
            "scope": ["all"],
            "workflow_mode": "product_workbench_vnext",
            "generation_contract": "combat_designer_v6_unified",
            "authoring_draft_id": draft.draft_id,
            "authoring_draft_revision": draft.revision,
            "reuse_core_from_run_id": source["run_id"],
            "comparison_run_id": comparison["run_id"],
            "stop_after_stage": "skill_mechanics",
            "stage_b_model_experiment": "deepseek-unlisted",
        }
        before_pro_requests = len(source_provider.requests) + len(comparison_provider.requests)
        rejected = client.post(
            "/api/combat-designer/ai/generation-runs",
            json=invalid_model_request,
        )
        assert rejected.status_code >= 400
        assert len(source_provider.requests) + len(comparison_provider.requests) == before_pro_requests

        missing_comparison = client.post(
            "/api/combat-designer/ai/generation-runs",
            json={
                **invalid_model_request,
                "stage_b_model_experiment": DEEPSEEK_V4_PRO_MODEL_ID,
                "comparison_run_id": None,
            },
        )
        assert missing_comparison.status_code >= 400
        assert len(source_provider.requests) + len(comparison_provider.requests) == before_pro_requests

        prepared_reuse = {
            "character_id": source_before.character_id,
            "brief": source_before.brief,
            "source_fingerprint": source_before.source_fingerprint,
            "character_context": source_before.character_context,
            "current_kit": source_before.base_kit,
        }
        service._validate_core_reuse_source(
            source_before,
            prepared_reuse,
            pro_configuration,
            cross_model_experiment=True,
        )
        for changed_field, changed_value in (
            ("character_id", "different-character"),
            ("brief", source_before.brief + " changed"),
            ("source_fingerprint", "different-canon-fingerprint"),
        ):
            mismatched = {**prepared_reuse, changed_field: changed_value}
            with pytest.raises(WebApplicationError):
                service._validate_core_reuse_source(
                    source_before,
                    mismatched,
                    pro_configuration,
                    cross_model_experiment=True,
                )
        draft_context = copy.deepcopy(source_before.character_context)
        snapshot = next(
            value for value in draft_context.values()
            if isinstance(value, dict) and value.get("draft_id") == draft.draft_id
        )
        snapshot["revision"] += 1
        with pytest.raises(WebApplicationError):
            service._validate_core_reuse_source(
                source_before,
                {**prepared_reuse, "character_context": draft_context},
                pro_configuration,
                cross_model_experiment=True,
            )
        with pytest.raises(WebApplicationError):
            service._validate_core_reuse_source(
                source_before,
                {
                    "character_id": source_before.character_id,
                    "brief": source_before.brief,
                    "source_fingerprint": source_before.source_fingerprint,
                    "character_context": source_before.character_context,
                    "current_kit": source_before.base_kit,
                },
                pro_configuration,
            )
        with pytest.raises(WebApplicationError):
            service._validate_stage_b_model_comparison(
                source_before,
                SimpleNamespace(**{**vars(comparison_before), "brief": comparison_before.brief + " mismatch"}),
                pro_configuration,
            )

        valid = _legacy_mechanics_as_intent(_authoring_ir_v1_payload())
        split_action_index = len(valid["skills"]["basic_attack"]["actions"])
        valid["skills"]["basic_attack"]["actions"].append({
            "kind": "damage",
            "unit": "percent_atk",
            "target": "enemy",
            "trigger_text": "分裂弹道独立命中",
            "timing_intent": None,
            "detail": "两道弹道分别结算",
            "runtime_gap": "Runtime 缺少能够区分独立分裂弹道的命中事件。",
        })
        pro_success = ProTestProvider([(json.dumps(valid, ensure_ascii=False), "stop")])
        active_provider[0] = pro_success
        comparison_request = {
            **invalid_model_request,
            "stage_b_model_experiment": DEEPSEEK_V4_PRO_MODEL_ID,
        }
        started = client.post(
            "/api/combat-designer/ai/generation-runs",
            json=comparison_request,
        )
        assert started.status_code == 202, started.text
        pro_run = _poll(client, started.json()["run_id"])

        assert pro_run["status"] == "SUCCEEDED", pro_run.get("error")
        assert pro_run["current_stage"] == "human_review"
        assert pro_run["stage_status"]["human_review"] == "REVIEW_REQUIRED"
        assert pro_run["provider"] == DEEPSEEK_OFFICIAL_PROVIDER_ID
        assert pro_run["model"] == DEEPSEEK_V4_PRO_MODEL_ID
        assert pro_run["stage_b_model_experiment"] == DEEPSEEK_V4_PRO_MODEL_ID
        assert pro_run["comparison_run_id"] == comparison["run_id"]
        assert pro_run["max_provider_calls"] == 1
        assert pro_run["resume_available"] is False
        assert pro_run["core_proposal"] == source["core_proposal"]
        assert pro_run["numeric_proposal"] is None and pro_run["final_kit"] is None
        assert pro_run["stage_status"]["numeric_constellations"] == "NOT_STARTED"
        assert pro_run["provider_transport_budget"]["limit"] == 6
        assert pro_run["provider_transport_budget"]["used"] == 1
        assert pro_run["provider_transport_budget"]["retries"] == 0
        assert len(pro_success.requests) == 1
        request = pro_success.requests[0]
        assert request["model"] == DEEPSEEK_V4_PRO_MODEL_ID
        assert request["max_output_tokens"] == COMPACT_OUTPUT_TOKEN_BUDGETS["skill_mechanics"] == 8192
        assert pro_route.profile.provider_options["extra_body"]["thinking"] == {
            "type": "disabled",
        }
        assert request["response_contract"].name == COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1
        assert request["response_contract"].mode.value == "json_object"
        assert request["messages"] == source_provider.requests[1]["messages"]
        split_gap_path = f"skills.basic_attack.actions[{split_action_index}].timing_intent"
        assert any(
            gap["field_path"] == split_gap_path
            and "独立分裂弹道" in gap["intent"]
            for gap in pro_run["skill_proposal"]["mechanic_program"]["capability_gaps"]
        )
        provenance = pro_run["stage_b_experiment_provenance"]
        assert provenance["source_run_id"] == source["run_id"]
        assert provenance["source_provider"] == DEEPSEEK_OFFICIAL_PROVIDER_ID
        assert provenance["source_model"] == DEEPSEEK_OFFICIAL_MODEL_ID
        assert provenance["target_model"] == DEEPSEEK_V4_PRO_MODEL_ID
        assert provenance["comparison_run_id"] == comparison["run_id"]
        assert provenance["source_digest"] == provenance["comparison_core_digest"]

        invalid_pro = ProTestProvider([('{"skills":', "stop")])
        active_provider[0] = invalid_pro
        failed_start = client.post(
            "/api/combat-designer/ai/generation-runs",
            json=comparison_request,
        )
        assert failed_start.status_code == 202, failed_start.text
        failed_pro_run = _poll(client, failed_start.json()["run_id"])
        assert failed_pro_run["status"] == "FAILED"
        assert failed_pro_run["skill_proposal"] is None
        assert failed_pro_run["provider_transport_budget"]["used"] == 1
        assert failed_pro_run["provider_transport_budget"]["retries"] == 0
        assert len(invalid_pro.requests) == 1
        assert failed_pro_run["error"]["details"]["automatic_repair_status"] == "NOT_ATTEMPTED"
        assert failed_pro_run["error"]["details"]["automatic_repair_reason"] == (
            "STAGE_B_EXPERIMENT_SINGLE_REQUEST_LIMIT"
        )
        assert failed_pro_run["error"]["details"]["diagnostic_artifact_status"] == "AVAILABLE"
        assert failed_pro_run["resume_available"] is False

        class RetryableProProvider(FakeProvider):
            def complete(self, **request):
                self.requests.append(request)
                raise ProviderClientError("network", retryable=True)

        retryable_pro = RetryableProProvider([])
        active_provider[0] = retryable_pro
        retryable_start = client.post(
            "/api/combat-designer/ai/generation-runs",
            json=comparison_request,
        )
        assert retryable_start.status_code == 202, retryable_start.text
        retryable_run = _poll(client, retryable_start.json()["run_id"])
        assert retryable_run["status"] == "FAILED"
        assert retryable_run["provider_transport_budget"]["used"] == 1
        assert retryable_run["provider_transport_budget"]["retries"] == 0
        assert retryable_run["provider_transport_budget"]["state_unknown"] == 1
        assert retryable_run["resume_available"] is False
        assert len(retryable_pro.requests) == 1

    assert len(source_provider.requests) + len(comparison_provider.requests) == before_pro_requests
    assert all(
        item["model"] == DEEPSEEK_OFFICIAL_MODEL_ID
        for item in [*source_provider.requests, *comparison_provider.requests]
    )
    assert service._provider_configuration().route.model_id == DEEPSEEK_OFFICIAL_MODEL_ID
    with PersistenceUnitOfWork(service.database_path) as unit:
        assert unit.combat_skillkit_generation_runs.get(source["run_id"]) == source_before
        assert unit.combat_skillkit_generation_runs.get(comparison["run_id"]) == comparison_before
        assert unit.combat_skillkit_drafts.get(draft.draft_id) == draft_before
    assert adapter.get_character(CHARACTER_ID).kit == canon_kit


@pytest.mark.parametrize(
    ("error_kind", "http_status", "expected_unknown"),
    [
        ("rate_limit", 429, 0),
        ("network", 503, 0),
        ("timeout", None, 1),
    ],
)
def test_retryable_provider_attempts_are_persisted_with_their_outcome(
    tmp_path,
    error_kind,
    http_status,
    expected_unknown,
) -> None:
    concept = _concept_v2()
    mechanics = _mechanics_v2()
    initial = _integrated_numeric_proposal(concept, mechanics)
    calibrated = _integrated_numeric_proposal(
        concept,
        mechanics,
        balance_adjustment=Decimal("10"),
    )
    provider = OneRetryableFailureProvider(
        [
            (json.dumps(item.model_dump(mode="json"), ensure_ascii=False), "stop")
            for item in (concept, mechanics, initial, calibrated)
        ],
        error_kind=error_kind,
        http_status=http_status,
    )
    service, _ = _service(tmp_path, provider)
    draft = _create_v6_input_draft(service)

    with TestClient(create_app(
        database_path=tmp_path / "studio.sqlite3",
        combat_designer_service=service,
    )) as client:
        started = _start_v6(client, draft.draft_id, draft.revision)
        run = _poll(client, started["run_id"])

    assert run["status"] == "SUCCEEDED", run.get("error")
    assert len(provider.requests) == 5
    budget = run["provider_transport_budget"]
    assert budget["used"] == 5
    assert budget["remaining"] == 1
    assert budget["retries"] == 1
    assert budget["state_unknown"] == expected_unknown
    assert budget["responses_received"] == 5 - expected_unknown
    with PersistenceUnitOfWork(service.database_path) as unit:
        stored_run = unit.combat_skillkit_generation_runs.get(started["run_id"])
    assert stored_run.status == "SUCCEEDED"
    assert len(stored_run.audits) >= 5


def test_provider_transport_reservation_is_atomic_and_survives_process_restart(tmp_path) -> None:
    service, _ = _service(tmp_path, FakeProvider([]))
    run_id = "transport-budget-race"
    _create_running_transport_budget_run(service, run_id)
    budget = combat_designer_module._RunProviderTransportBudget(
        service,
        run_id,
        "core_concept",
    )
    for index in range(5):
        attempt_id = f"seed-{index}"
        budget.reserve_attempt(
            transport_attempt_id=attempt_id,
            logical_invocation_id=f"seed-logical-{index}",
            attempt_index=1,
            provider="deepseek_official",
            model="deepseek-flash",
            response_contract="combat_skillkit_concept_ir_v2",
        )
        budget.mark_dispatched(transport_attempt_id=attempt_id)
        budget.complete_attempt(
            transport_attempt_id=attempt_id,
            outcome="RESPONSE_RECEIVED",
            http_status=200,
            request_id=f"fake-{index}",
            input_tokens=1,
            output_tokens=1,
            total_tokens=2,
        )

    barrier = threading.Barrier(2)
    outcomes: list[str] = []
    outcome_lock = threading.Lock()

    def reserve_last_slot(attempt_id: str) -> None:
        barrier.wait(timeout=5)
        try:
            budget.reserve_attempt(
                transport_attempt_id=attempt_id,
                logical_invocation_id=f"logical-{attempt_id}",
                attempt_index=1,
                provider="deepseek_official",
                model="deepseek-flash",
                response_contract="combat_skillkit_concept_ir_v2",
            )
            budget.mark_dispatched(transport_attempt_id=attempt_id)
        except combat_designer_module.TransportAttemptBudgetExceeded:
            result = "BLOCKED"
        else:
            result = "RESERVED"
        with outcome_lock:
            outcomes.append(result)

    threads = [
        threading.Thread(target=reserve_last_slot, args=(f"race-{index}",))
        for index in range(2)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert all(not thread.is_alive() for thread in threads)
    assert sorted(outcomes) == ["BLOCKED", "RESERVED"]

    with PersistenceUnitOfWork(service.database_path) as unit:
        current = unit.combat_skillkit_generation_runs.get(run_id)
    budget_status = combat_designer_module._provider_transport_budget_projection(current.audits)
    assert budget_status["used"] == 6
    assert budget_status["remaining"] == 0
    assert budget_status["responses_received"] == 5
    assert budget_status["dispatched"] == 6
    assert budget_status["state_unknown"] == 1
    assert budget_status["reserved"] == 0
    assert budget_status["blocked"] == 1

    source_root = Path(__file__).resolve().parents[1]
    code = "\n".join((
        "import sys",
        "from types import SimpleNamespace",
        "from web.services.combat_designer import _RunProviderTransportBudget",
        "from agents.reliability import TransportAttemptBudgetExceeded",
        "budget = _RunProviderTransportBudget(SimpleNamespace(database_path=sys.argv[1]), sys.argv[2], 'core_concept')",
        "try:",
        "    budget.reserve_attempt(transport_attempt_id='after-restart', logical_invocation_id='restart-logical', attempt_index=1, provider='deepseek_official', model='deepseek-flash', response_contract='combat_skillkit_concept_ir_v2')",
        "except TransportAttemptBudgetExceeded as error:",
        "    print('BLOCKED', error.used, error.limit)",
        "else:",
        "    raise SystemExit('budget was reset after process restart')",
    ))
    environment = {
        key: os.environ[key]
        for key in ("PATH", "SystemRoot", "WINDIR", "TEMP", "TMP")
        if key in os.environ
    }
    environment["PYTHONPATH"] = os.pathsep.join((
        str(source_root / "src"),
        site.getusersitepackages(),
    ))
    environment["LOCALAPPDATA"] = str(tmp_path / "restart-local-data")
    result = subprocess.run(
        [sys.executable, "-B", "-c", code, str(service.database_path), run_id],
        check=False,
        capture_output=True,
        text=True,
        env=environment,
        timeout=20,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "BLOCKED 6 6"
    with PersistenceUnitOfWork(service.database_path) as unit:
        after_restart = unit.combat_skillkit_generation_runs.get(run_id)
    assert combat_designer_module._provider_transport_budget_projection(
        after_restart.audits
    )["used"] == 6
    stage_status = dict(after_restart.stage_status)
    stage_status["core_concept"] = "FAILED"
    with PersistenceUnitOfWork(service.database_path) as unit:
        current = unit.combat_skillkit_generation_runs.get(run_id)
        unit.combat_skillkit_generation_runs.update(
            run_id,
            expected_revision=current.revision,
            status="FAILED",
            stage_status=stage_status,
        )
    with pytest.raises(WebApplicationError) as error:
        service.resume_ai_generation_run(run_id)
    assert error.value.code == "CALL_BUDGET_EXHAUSTED"


def test_legacy_run_transport_audits_consume_the_same_budget_after_resume(tmp_path) -> None:
    service, _ = _service(tmp_path, FakeProvider([]))
    run_id = "legacy-transport-budget-resume"
    _create_running_transport_budget_run(service, run_id)
    with PersistenceUnitOfWork(service.database_path) as unit:
        current = unit.combat_skillkit_generation_runs.get(run_id)
        stage_status = dict(current.stage_status)
        stage_status["core_concept"] = "FAILED"
        unit.combat_skillkit_generation_runs.update(
            run_id,
            expected_revision=current.revision,
            status="FAILED",
            current_stage="core_concept",
            stage_status=stage_status,
            audits=[{
                "stage": "core_concept",
                "attempt_id": "legacy-initial-call",
                "attempt_kind": "INITIAL_GENERATION",
                "provider_call_status": "UNKNOWN",
                "attempt_count": 5,
                "retry_count": 4,
            }],
        )
        failed = unit.combat_skillkit_generation_runs.get(run_id)

    failed_budget = combat_designer_module._provider_transport_budget_projection(
        failed.audits
    )
    assert failed_budget["used"] == 5
    assert failed_budget["remaining"] == 1
    assert failed_budget["legacy_detail_complete"] is True
    incomplete_legacy_budget = combat_designer_module._provider_transport_budget_projection([
        {
            "stage": "skill_mechanics",
            "attempt_id": "legacy-call-without-transport-detail",
            "attempt_kind": "INITIAL_GENERATION",
            "provider_call_status": "RESPONSE_RECEIVED",
        }
    ])
    assert incomplete_legacy_budget["used"] == 1
    assert incomplete_legacy_budget["remaining"] == 5
    assert incomplete_legacy_budget["legacy_detail_complete"] is False

    stage_status["core_concept"] = "RUNNING"
    with PersistenceUnitOfWork(service.database_path) as unit:
        current = unit.combat_skillkit_generation_runs.get(run_id)
        unit.combat_skillkit_generation_runs.update(
            run_id,
            expected_revision=current.revision,
            status="RUNNING",
            current_stage="core_concept",
            stage_status=stage_status,
            resume_count=1,
        )

    budget = combat_designer_module._RunProviderTransportBudget(
        service,
        run_id,
        "core_concept",
    )
    budget.reserve_attempt(
        transport_attempt_id="resumed-sixth-attempt",
        logical_invocation_id="resumed-call",
        attempt_index=1,
        provider="deepseek_official",
        model="deepseek-flash",
        response_contract="combat_skillkit_concept_ir_v2",
    )
    budget.mark_dispatched(transport_attempt_id="resumed-sixth-attempt")
    budget.complete_attempt(
        transport_attempt_id="resumed-sixth-attempt",
        outcome="UNKNOWN",
        http_status=None,
        request_id=None,
        input_tokens=None,
        output_tokens=None,
        total_tokens=None,
    )
    with pytest.raises(combat_designer_module.TransportAttemptBudgetExceeded):
        budget.reserve_attempt(
            transport_attempt_id="resumed-blocked-seventh-attempt",
            logical_invocation_id="resumed-call",
            attempt_index=2,
            provider="deepseek_official",
            model="deepseek-flash",
            response_contract="combat_skillkit_concept_ir_v2",
        )

    with PersistenceUnitOfWork(service.database_path) as unit:
        current = unit.combat_skillkit_generation_runs.get(run_id)
    final_budget = combat_designer_module._provider_transport_budget_projection(
        current.audits
    )
    assert final_budget["used"] == 6
    assert final_budget["remaining"] == 0
    assert final_budget["state_unknown"] == 6
    assert final_budget["blocked"] == 1


def test_v6_stage_c_failure_preserves_the_input_draft_and_initial_design(tmp_path) -> None:
    concept = _concept_v2()
    mechanics = _mechanics_v2()
    initial = _integrated_numeric_proposal(concept, mechanics)
    invalid_calibration = _integrated_numeric_proposal(
        concept,
        mechanics,
        mechanism_adjustment=Decimal("1"),
    )
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(mechanics.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(initial.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(invalid_calibration.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(invalid_calibration.model_dump(mode="json"), ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    draft_record = _create_v6_input_draft(service)
    before_payload_hash = _draft_content_fingerprint(draft_record.payload)
    app = create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)

    with TestClient(app) as client:
        accepted = _start_v6(client, draft_record.draft_id, draft_record.revision)
        result = _poll(client, accepted["run_id"])

    assert result["status"] == "FAILED"
    assert result["current_stage"] == "numeric_constellations"
    assert result["error"]["code"] == "COMBAT_SKILLKIT_CALIBRATION_CHANGED_MECHANISM_VALUE"
    assert result["numeric_proposal"] is None
    assert result["integrated_numeric_design"]["status"] == "INITIAL_DESIGN_READY"
    assert result["stage_status"]["initial_numeric_design"] == "SUCCEEDED"
    assert len(provider.requests) == 5
    with PersistenceUnitOfWork(service.database_path) as unit:
        after = unit.combat_skillkit_drafts.get(draft_record.draft_id)
    assert after.revision == draft_record.revision
    assert _draft_content_fingerprint(after.payload) == before_payload_hash


def test_v6_stage_b_schema_failure_preserves_the_input_draft(tmp_path) -> None:
    concept = _concept_v2()
    mechanics = _mechanics_v2()
    invalid_mechanics = mechanics.model_dump(mode="json")
    invalid_mechanics["skills"].pop("e")
    invalid_mechanics_payload = json.dumps(invalid_mechanics, ensure_ascii=False)
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (invalid_mechanics_payload, "stop"),
        (invalid_mechanics_payload, "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    draft_record = _create_v6_input_draft(service)
    before_payload_hash = _draft_content_fingerprint(draft_record.payload)
    app = create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)

    with TestClient(app) as client:
        accepted = _start_v6(client, draft_record.draft_id, draft_record.revision)
        result = _poll(client, accepted["run_id"])

    assert result["status"] == "FAILED"
    assert result["persisted_status"] == "FAILED"
    assert result["effective_status"] == "FAILED"
    assert result["current_stage"] == "skill_mechanics"
    assert result["skill_proposal"] is None
    assert result["core_proposal"] is not None
    assert result["error"]["code"] == "COMBAT_SKILLKIT_SKILL_IR_INVALID"
    assert len(provider.requests) == 3
    with PersistenceUnitOfWork(service.database_path) as unit:
        after = unit.combat_skillkit_drafts.get(draft_record.draft_id)
        authoring_drafts = [
            item for item in unit.combat_skillkit_drafts.list_for_character(CHARACTER_ID)
            if item.schema_version == "combat_authoring_draft_v1"
        ]
    assert after.revision == draft_record.revision
    assert _draft_content_fingerprint(after.payload) == before_payload_hash
    assert len(authoring_drafts) == 1


def test_v6_numeric_fields_are_recovered_before_spending_a_repair_call(tmp_path) -> None:
    """Reproduce the three misplaced fields together, including a real calibration change."""
    concept, mechanics = _concept_v2(), _mechanics_v2()
    initial = _integrated_numeric_proposal(concept, mechanics).model_dump(mode="json")
    calibrated = _integrated_numeric_proposal(
        concept, mechanics, balance_adjustment=Decimal("10"),
    ).model_dump(mode="json")
    expected = copy.deepcopy(calibrated["design_basis"]["calibration_changes"])
    assert expected
    for proposal in (initial, calibrated):
        c5 = proposal["constellations"][4]
        c5["axis_mode_overrides"] = c5.pop("q_mode_overrides")
        basis = proposal["design_basis"]
        basis["parameter_rationales"][2]["label"] = "Extra display label"
        proposal["calibration_changes"] = basis.pop("calibration_changes")
    provider = FakeProvider([
        (concept.model_dump_json(), "stop"), (mechanics.model_dump_json(), "stop"),
        (json.dumps(initial), "stop"), (json.dumps(calibrated), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    draft = _create_v6_input_draft(service)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        started = _start_v6(client, draft.draft_id, draft.revision)
        result = _poll(client, started["run_id"])
    assert result["status"] == "SUCCEEDED", result["error"]
    assert len(provider.requests) == 4
    assert result["provider_transport_budget"]["remaining"] == 2
    assert not any(item.get("attempt_kind") == "AI_REPAIR" for item in result["audits"])
    stored = service._load_generation_run(result["run_id"])
    audits = {item["stage"]: item for item in stored.audits}
    assert audits["numeric_constellations"]["calibration_changes"] == expected
    for stage in ("initial_numeric_design", "numeric_constellations"):
        paths = {op["source_path"] for op in audits[stage]["normalization_operations"]}
        assert {"constellations[4].axis_mode_overrides", "design_basis.parameter_rationales[2].label",
                "calibration_changes"} <= paths
    with PersistenceUnitOfWork(service.database_path) as unit:
        assert unit.combat_skillkit_drafts.get(draft.draft_id).payload == draft.payload


def test_initial_numeric_repair_fixes_only_the_diagnosed_entry(tmp_path) -> None:
    concept, mechanics = _concept_v2(), _mechanics_v2()
    valid = _integrated_numeric_proposal(concept, mechanics).model_dump(mode="json")
    invalid = copy.deepcopy(valid)
    invalid["values"][0]["value"] = "not-a-number"
    invalid["design_basis"]["parameter_rationales"][0]["label"] = "presentation only"
    repair = copy.deepcopy(valid)
    # The correction must bind to the diagnosed ID even when the order changes.
    repair["values"].reverse()
    repair["values"][0]["value"] = "87654"
    provider = FakeProvider([
        (concept.model_dump_json(), "stop"), (mechanics.model_dump_json(), "stop"),
        (json.dumps(invalid), "stop"), (json.dumps(repair), "stop"), (json.dumps(valid), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    draft = _create_v6_input_draft(service)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        started = _start_v6(client, draft.draft_id, draft.revision)
        result = _poll(client, started["run_id"])
    assert result["status"] == "SUCCEEDED", result["error"]
    assert len(provider.requests) == 5
    initial = result["integrated_numeric_design"]["initial"]["proposal"]
    assert [entry["value"] for entry in initial["values"]] == [entry["value"] for entry in valid["values"]]
    assert result["provider_transport_budget"]["remaining"] == 1


def test_numeric_projection_never_discards_conflicting_or_mechanical_content():
    raw = {
        "design_basis": {"calibration_changes": []},
        "calibration_changes": [{"target_id": "unapproved"}],
        "constellations": [{
            "q_mode_overrides": [{"mode_name": "mode_a", "action_time_seconds": 1}],
            "axis_mode_overrides": [{"mode_name": "mode_a", "action_time_seconds": True}],
        }],
        "new_damage_rule": {"amount": 50},
    }
    before = copy.deepcopy(raw)
    projected = combat_designer_module._normalize_numeric_proposal_v2_payload(raw)
    assert projected == before and raw == before
    raw["calibration_changes"] = []
    raw["constellations"][0]["axis_mode_overrides"][0]["action_time_seconds"] = 1
    projected = combat_designer_module._normalize_numeric_proposal_v2_payload(raw)
    assert "calibration_changes" not in projected
    assert "axis_mode_overrides" not in projected["constellations"][0]
    assert projected["constellations"][0]["q_mode_overrides"] == before["constellations"][0]["q_mode_overrides"]
    assert "axis_mode_overrides" in raw["constellations"][0]


def test_numeric_projection_retains_real_q_timing_and_uses_only_catalog_metadata():
    concept, mechanics = _concept_v2(severine=True), _mechanics_v2(severine=True)
    initial = _integrated_numeric_proposal(concept, mechanics)
    raw = initial.model_dump(mode="json")
    c5 = raw["constellations"][4]
    assert c5["q_mode_overrides"]
    c5["axis_mode_overrides"] = c5.pop("q_mode_overrides")
    raw["values"][0].pop("unit")
    raw["values"][0].pop("target_id")
    raw["values"][1].pop("authoring_id")
    normalized = combat_designer_module._normalize_numeric_proposal_v2_payload(
        raw, targets=build_numeric_targets(concept, mechanics),
    )
    assert normalized == initial.model_dump(mode="json")
    assert CombatAuthoringNumericProposalIRV2.model_validate(normalized) == initial
    assert "unit" not in raw["values"][0]
    assert "axis_mode_overrides" in raw["constellations"][4]


def test_v6_initial_numeric_target_mismatch_fails_closed_without_draft_write(tmp_path) -> None:
    concept = _concept_v2()
    mechanics = _mechanics_v2()
    initial = _integrated_numeric_proposal(concept, mechanics).model_dump(mode="json")
    initial["values"][0]["target_id"] = "damage_target_from_another_skill"
    invalid_initial = json.dumps(initial, ensure_ascii=False)
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(mechanics.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (invalid_initial, "stop"),
        (invalid_initial, "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    draft_record = _create_v6_input_draft(service)
    before_payload_hash = _draft_content_fingerprint(draft_record.payload)
    app = create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)

    with TestClient(app) as client:
        accepted = _start_v6(client, draft_record.draft_id, draft_record.revision)
        result = _poll(client, accepted["run_id"])

    assert result["status"] == "FAILED"
    assert result["current_stage"] == "initial_numeric_design"
    assert result["error"]["code"] == "COMBAT_SKILLKIT_INITIAL_NUMERIC_DESIGN_INVALID"
    details = result["error"]["details"]
    assert details["automatic_repair_reason"] == "NUMERIC_BINDING_CONFLICT"
    assert details["diagnostic_artifact_status"] == "AVAILABLE"
    artifact = service.response_artifact_store.load(details["diagnostic_artifact_id"], expected_run_id=accepted["run_id"])
    assert artifact["stage"] == "initial_numeric_design"
    assert artifact["structured_output"] == initial
    assert result["skill_proposal"] is not None
    assert result["numeric_proposal"] is None
    assert len(provider.requests) == 3
    with PersistenceUnitOfWork(service.database_path) as unit:
        after = unit.combat_skillkit_drafts.get(draft_record.draft_id)
    assert after.revision == draft_record.revision
    assert _draft_content_fingerprint(after.payload) == before_payload_hash


def test_v6_generation_contract_is_explicit_and_only_valid_in_vnext(tmp_path) -> None:
    service, _ = _service(tmp_path, FakeProvider([]))
    with pytest.raises(WebApplicationError):
        service._prepare_staged_generation({
            "character_id": CHARACTER_ID,
            "brief": BRIEF,
            "scope": ["all"],
            "workflow_mode": "legacy_full",
            "generation_contract": "combat_designer_v6_unified",
        })
    with pytest.raises(WebApplicationError):
        service._prepare_staged_generation({
            "character_id": CHARACTER_ID,
            "brief": BRIEF,
            "scope": ["all"],
            "workflow_mode": "product_workbench_vnext",
            "generation_contract": "unknown_generation_contract",
        })


def test_v6_stage_a_provider_timeout_keeps_the_input_draft_unchanged(tmp_path) -> None:
    class TimeoutProvider:
        def __init__(self) -> None:
            self.requests: list[dict] = []

        def complete(self, **request):
            self.requests.append(request)
            raise ModelTimeoutError("synthetic Stage A timeout")

    provider = TimeoutProvider()
    service, _ = _service(tmp_path, provider)
    draft_record = _create_v6_input_draft(service)
    before_payload_hash = _draft_content_fingerprint(draft_record.payload)
    app = create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)

    with TestClient(app) as client:
        accepted = _start_v6(client, draft_record.draft_id, draft_record.revision)
        result = _poll(client, accepted["run_id"])

    assert result["status"] == "FAILED"
    assert result["current_stage"] == "core_concept"
    assert result["core_proposal"] is None
    assert result["error"]["details"]["reason_code"] == "PROVIDER_TIMEOUT"
    assert len(provider.requests) == 1
    with PersistenceUnitOfWork(service.database_path) as unit:
        after = unit.combat_skillkit_drafts.get(draft_record.draft_id)
    assert after.revision == draft_record.revision
    assert _draft_content_fingerprint(after.payload) == before_payload_hash


def test_v5_stage_c_cannot_silently_change_mechanism_deciding_numeric_targets(tmp_path) -> None:
    concept = _concept_v2()
    mechanics = _mechanics_v2()
    initial = _integrated_numeric_proposal(concept, mechanics)
    unapproved_calibration = _integrated_numeric_proposal(
        concept,
        mechanics,
        mechanism_adjustment=Decimal("1"),
    )
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(mechanics.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(initial.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(unapproved_calibration.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(unapproved_calibration.model_dump(mode="json"), ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    app = create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)

    with TestClient(app) as client:
        accepted = _start(client)
        result = _poll(client, accepted["run_id"])

    assert result["status"] == "FAILED"
    assert result["current_stage"] == "numeric_constellations"
    assert result["error"]["code"] == "COMBAT_SKILLKIT_CALIBRATION_CHANGED_MECHANISM_VALUE"
    assert result["numeric_proposal"] is None
    assert result["integrated_numeric_design"]["status"] == "INITIAL_DESIGN_READY"
    assert len(provider.requests) == 5  # initial call plus the one bounded correction


def test_v6_candidate_review_applies_full_and_partial_choices_with_cas(tmp_path) -> None:
    concept = _concept_v2()
    mechanics = _mechanics_v2()
    initial = _integrated_numeric_proposal(concept, mechanics)
    calibrated = _integrated_numeric_proposal(
        concept,
        mechanics,
        balance_adjustment=Decimal("10"),
    )
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(mechanics.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(initial.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(calibrated.model_dump(mode="json"), ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    source = _create_v6_input_draft(service)
    app = create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)

    with TestClient(app) as client:
        accepted_run = _start_v6(client, source.draft_id, source.revision)
        run = _poll(client, accepted_run["run_id"])
        assert run["status"] == "SUCCEEDED", json.dumps(run.get("error"), ensure_ascii=False)

        partial_selection = {
            "mode": "PARTIAL",
            "skill_slots": ["e"],
            "constellation_ids": [],
            "numeric_target_ids": [],
            "numeric_source_default": "INITIAL",
            "numeric_source_overrides": {},
            "include_core_concept": False,
            "include_states": False,
        }
        impact = client.post(
            f"/api/combat-designer/ai/generation-runs/{accepted_run['run_id']}/authoring-draft/candidate-impact",
            json={"expected_draft_revision": source.revision, "selection": partial_selection},
        )
        assert impact.status_code == 200, impact.text
        assert any("q" in item.get("required_slots", []) for item in impact.json()["dependencies"])
        assert "q" in impact.json()["blockers"][0]["required_slots"]

        with PersistenceUnitOfWork(service.database_path) as unit:
            before_blocked_apply = unit.combat_skillkit_drafts.get(source.draft_id)
        blocked_apply = client.post(
            f"/api/combat-designer/ai/generation-runs/{accepted_run['run_id']}/authoring-draft/apply-candidate",
            json={"expected_draft_revision": source.revision, "selection": partial_selection},
        )
        assert blocked_apply.status_code == 409
        with PersistenceUnitOfWork(service.database_path) as unit:
            after_blocked_apply = unit.combat_skillkit_drafts.get(source.draft_id)
        assert after_blocked_apply.revision == before_blocked_apply.revision
        assert after_blocked_apply.payload == before_blocked_apply.payload

        partial_selection["skill_slots"] = ["support"]
        support_impact = client.post(
            f"/api/combat-designer/ai/generation-runs/{accepted_run['run_id']}/authoring-draft/candidate-impact",
            json={"expected_draft_revision": source.revision, "selection": partial_selection},
        )
        assert support_impact.status_code == 200, support_impact.text
        assert support_impact.json()["blockers"] == []
        partial_saved = client.post(
            f"/api/combat-designer/ai/generation-runs/{accepted_run['run_id']}/authoring-draft/apply-candidate",
            json={"expected_draft_revision": source.revision, "selection": partial_selection},
        )
        assert partial_saved.status_code == 200, partial_saved.text
        partial_draft = partial_saved.json()["draft"]
        assert partial_draft["draft_id"] == source.draft_id
        assert partial_draft["revision"] == source.revision + 1
        with PersistenceUnitOfWork(service.database_path) as unit:
            after_partial = unit.combat_skillkit_drafts.get(source.draft_id)
        for slot in ("basic_attack", "passive", "e", "q"):
            assert after_partial.payload["skills"][slot] == source.payload["skills"][slot]
        assert after_partial.payload["skills"]["support"]["name"] != source.payload["skills"]["support"]["name"]

        full_after_partial = client.post(
            f"/api/combat-designer/ai/generation-runs/{accepted_run['run_id']}/authoring-draft/apply-candidate",
            json={
                "expected_draft_revision": partial_saved.json()["draft"]["revision"],
                "selection": {
                    "mode": "FULL",
                    "numeric_source_default": "INITIAL",
                },
            },
        )
        assert full_after_partial.status_code == 409, full_after_partial.text
        assert full_after_partial.json()["error"]["code"] == "COMBAT_V6_FULL_AFTER_PARTIAL_NOT_ALLOWED"
        assert any(
            blocker["code"] == "V6_FULL_AFTER_PARTIAL_NOT_ALLOWED"
            for blocker in full_after_partial.json()["error"]["details"]["blockers"]
        )
        with PersistenceUnitOfWork(service.database_path) as unit:
            after_rejected_full = unit.combat_skillkit_drafts.get(source.draft_id)
            run_after_rejected_full = unit.combat_skillkit_generation_runs.get(accepted_run["run_id"])
        assert after_rejected_full.revision == partial_draft["revision"]
        assert len([
            item for item in run_after_rejected_full.audits
            if item.get("stage") == "v6_candidate_acceptance"
        ]) == 1

        # An unrelated editor update makes the accepted candidate stale. A later
        # apply must retain this newer content and report a CAS conflict.
        with PersistenceUnitOfWork(service.database_path) as unit:
            current = unit.combat_skillkit_drafts.get(source.draft_id)
            externally_edited = copy.deepcopy(current.payload)
            externally_edited["creative_brief"] = "并发编辑后保留的内容。"
            unit.combat_skillkit_drafts.update(
                current.draft_id,
                current.revision,
                payload=externally_edited,
                source_fingerprint=current.source_fingerprint,
            )
            unit.commit()
            newest = unit.combat_skillkit_drafts.get(source.draft_id)
        stale_apply = client.post(
            f"/api/combat-designer/ai/generation-runs/{accepted_run['run_id']}/authoring-draft/apply-candidate",
            json={
                "expected_draft_revision": partial_draft["revision"],
                "selection": partial_selection,
            },
        )
        assert stale_apply.status_code == 409
        with PersistenceUnitOfWork(service.database_path) as unit:
            after_stale_apply = unit.combat_skillkit_drafts.get(source.draft_id)
            preserved_run = unit.combat_skillkit_generation_runs.get(accepted_run["run_id"])
        assert after_stale_apply.revision == newest.revision
        assert after_stale_apply.payload["creative_brief"] == "并发编辑后保留的内容。"
        assert preserved_run.status == "SUCCEEDED"
        assert len([item for item in preserved_run.audits if item.get("stage") == "v6_candidate_acceptance"]) == 1


@pytest.fixture
def accepted_v6_for_skill_revision(tmp_path):
    concept = _concept_v2()
    mechanics = _mechanics_v2()
    initial = _integrated_numeric_proposal(concept, mechanics)
    stages = (concept, mechanics, initial, initial)
    provider = FakeProvider([(json.dumps(stage.model_dump(mode="json")), "stop") for stage in stages])
    service, world = _service(tmp_path, provider)
    source = _create_v6_input_draft(service)
    canonical_before = world.get_character(CHARACTER_ID).kit
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        started = _start_v6(client, source.draft_id, source.revision)
        original_run = _poll(client, started["run_id"])
        assert original_run["status"] == "SUCCEEDED", original_run.get("error")
        run_url = f"/api/combat-designer/ai/generation-runs/{started['run_id']}"
        saved = client.post(f"{run_url}/authoring-draft/apply-candidate", json={
            "expected_draft_revision": source.revision,
            "selection": {"mode": "FULL", "numeric_source_default": "INITIAL"},
        })
        assert saved.status_code == 200, saved.text
        yield client, provider, service, run_url, saved.json()["draft"], original_run
        assert world.get_character(CHARACTER_ID).kit == canonical_before


def test_full_kit_runtime_gap_requires_review_not_more_numbers(accepted_v6_for_skill_revision):
    """A known simulation limitation is independent of complete, bound numeric values."""
    client, provider, service, _, saved, _ = accepted_v6_for_skill_revision
    draft = CombatAuthoringDraftV1.model_validate(saved["draft"])
    gap = MechanicCapabilityGapV1(
        gap_id="future_delayed_settlement",
        intent="保留跨行动的后续效果。",
        missing_primitive="delayed_settlement",
        represented_part="触发动作可记录。",
        unrepresented_part="模拟器无法跨行动结算。",
        affects_numeric_simulation=True,
        requires_human_input=True,
        recommended_extension="补充延迟结算事件。",
    )
    program = MechanicProgramProposalV1(capability_gaps=[gap])
    draft = bind_authoring_mechanic_program(draft, program)
    with PersistenceUnitOfWork(service.database_path) as unit:
        record = unit.combat_skillkit_drafts.update(
            saved["draft_id"], expected_revision=saved["revision"],
            payload=draft.model_dump(mode="json"), source_fingerprint=saved["source_fingerprint"],
        )
    draft_url = f"/api/combat-designer/authoring-drafts/{record.draft_id}"
    reopened = client.get(draft_url).json()
    assert reopened["completion_plan"]["needs_numeric_values"] is False
    assert any(item.get("gap_id") == gap.gap_id for item in reopened["runtime_gaps"])
    assert reopened["runtime_status"] == "NOT_FINALIZED"
    blocked = client.post(f"{draft_url}/finalize", json={"expected_revision": record.revision})
    assert blocked.status_code == 422
    assert blocked.json()["error"]["code"] == "COMBAT_AUTHORING_RUNTIME_GAP_ACK_REQUIRED"
    # Removing an actual value from the same design must still trigger numeric completion.
    draft.numeric.values.clear()
    record = SimpleNamespace(**{**vars(record), "payload": draft.model_dump(mode="json")})
    assert service._authoring_draft_payload(record)["completion_plan"]["needs_numeric_values"] is True
    assert len(provider.requests) == 4


def _v6_skill_revision_request(draft, slot="e"):
    return {
        "slot": slot,
        "instruction": "只调整所选技能的说明，保留原有机制和其他技能。",
        "draft_id": draft["draft_id"],
        "expected_revision": draft["revision"],
        "request_id": "b" * 32,
        "authorized_provider_call": True,
    }


def _v6_skill_revision_response(draft, slot="e"):
    current = draft["draft"]["skills"][slot]["typed_mechanic"]
    intent = _legacy_mechanics_as_intent({"skills": {slot: current}})["skills"][slot]
    intent["description"] = "定向修订后的技能说明。"
    return {"schema_version": COMBAT_AUTHORING_SKILL_INTENT_IR_V1, "slot": slot, "skill": intent}


def _v6_skill_typed_review_request(draft, proposal, status, *, typed_mappings=None, rationale=""):
    return {
        "draft_id": draft["draft_id"],
        "expected_revision": draft["revision"],
        "proposal_content_fingerprint": proposal["typed_text_review"]["proposal_content_fingerprint"],
        "status": status,
        "typed_mappings": typed_mappings or [],
        "rationale": rationale,
    }


def _v6_first_structured_action_path(skill):
    mechanic = skill["typed_mechanic"]
    if mechanic.get("actions"):
        return "/typed_mechanic/actions/0/kind"
    if mechanic.get("modes") and mechanic["modes"][0].get("actions"):
        return "/typed_mechanic/modes/0/actions/0/kind"
    raise AssertionError("The synthetic V6 skill has no Typed action to map.")


def test_v6_typed_review_allows_only_existing_reactive_damage_source_fields():
    # Reactive damage is a current V6 Typed source field lowered to the same
    # Generic Mechanic Program; review must not mistake it for free prose.
    payload = {
        "proposal_ir": {
            "source_intent_ir": {
                "reactive_damage": [{
                    "trigger_text": "后续 E 命中时消耗霜线并造成伤害。",
                    "source_skill_slots": ["e"],
                    "consume_state": True,
                }],
                "name": "design metadata is not executable mapping evidence",
            },
        },
        "proposal_mechanic_program": {"rules": [{"rule_id": "compiled_rule"}]},
    }

    assert combat_designer_module._v6_typed_review_pointer_value(
        payload,
        "/proposal_ir/source_intent_ir/reactive_damage/0/trigger_text",
    ) == "后续 E 命中时消耗霜线并造成伤害。"
    assert combat_designer_module._v6_typed_review_pointer_value(
        payload,
        "/proposal_ir/source_intent_ir/reactive_damage/0/consume_state",
    ) is True
    assert combat_designer_module._v6_typed_review_pointer_value(
        payload,
        "/proposal_ir/source_intent_ir/name",
    ) is None
    assert combat_designer_module._v6_typed_review_pointer_value(
        payload,
        "/proposal_mechanic_program/rules/0/rule_id",
    ) is None


def test_fake_baseline_and_revalidation_runs_have_independent_transport_budgets(tmp_path) -> None:
    """Use a fresh accepted V6 Run for revalidation instead of reusing Fake baseline budget."""

    concept = _concept_v2()
    mechanics = _mechanics_v2()
    initial = _integrated_numeric_proposal(concept, mechanics)
    calibrated = _integrated_numeric_proposal(
        concept,
        mechanics,
        balance_adjustment=Decimal("10"),
    )
    stage_responses = [
        (json.dumps(stage.model_dump(mode="json"), ensure_ascii=False), "stop")
        for stage in (concept, mechanics, initial, calibrated)
    ]
    provider = FakeProvider([*stage_responses, *stage_responses])
    service, _ = _service(tmp_path, provider)
    source = _create_v6_input_draft(service)
    app = create_app(database_path=service.database_path, combat_designer_service=service)

    with TestClient(app) as client:
        baseline_start = _start_v6(client, source.draft_id, source.revision)
        baseline_run_id = baseline_start["run_id"]
        assert baseline_start["provider_transport_budget"]["used"] == 0
        assert baseline_start["provider_transport_budget"]["limit"] == 6

        baseline = _poll(client, baseline_run_id)
        assert baseline["status"] == "SUCCEEDED", baseline.get("error")
        assert baseline["provider_transport_budget"]["used"] == 4
        baseline_apply = client.post(
            f"/api/combat-designer/ai/generation-runs/{baseline_run_id}/authoring-draft/apply-candidate",
            json={
                "expected_draft_revision": source.revision,
                "selection": {"mode": "FULL", "numeric_source_default": "INITIAL"},
            },
        )
        assert baseline_apply.status_code == 200, baseline_apply.text
        baseline_draft = baseline_apply.json()["draft"]
        baseline_history = client.get(
            f"/api/combat-designer/ai/generation-runs/{baseline_run_id}"
        ).json()["audits"]

        # The offline analogue of the later real-provider run starts with a
        # distinct Run ID and a fresh ledger. The accepted Draft remains the
        # same, so the normal revision eligibility and CAS path are exercised.
        revalidation_start = _start_v6(
            client,
            baseline_draft["draft_id"],
            baseline_draft["revision"],
        )
        revalidation_run_id = revalidation_start["run_id"]
        assert revalidation_run_id != baseline_run_id
        assert revalidation_start["provider_transport_budget"]["used"] == 0
        assert revalidation_start["provider_transport_budget"]["remaining"] == 6

        revalidation = _poll(client, revalidation_run_id)
        assert revalidation["status"] == "SUCCEEDED", revalidation.get("error")
        assert revalidation["provider_transport_budget"]["used"] == 4
        revalidation_apply = client.post(
            f"/api/combat-designer/ai/generation-runs/{revalidation_run_id}/authoring-draft/apply-candidate",
            json={
                "expected_draft_revision": baseline_draft["revision"],
                "selection": {"mode": "FULL", "numeric_source_default": "INITIAL"},
            },
        )
        assert revalidation_apply.status_code == 200, revalidation_apply.text
        revalidation_draft = revalidation_apply.json()["draft"]
        draft_hash_before_revision = _draft_content_fingerprint(revalidation_draft["draft"])

        provider.responses.append((
            json.dumps(_v6_skill_revision_response(revalidation_draft), ensure_ascii=False),
            "stop",
        ))
        revision = client.post(
            f"/api/combat-designer/ai/generation-runs/{revalidation_run_id}/authoring-draft/propose-skill",
            json=_v6_skill_revision_request(revalidation_draft),
        )
        assert revision.status_code == 200, revision.text
        assert revision.json()["status"] == "REVIEW_REQUIRED"

        baseline_after = client.get(
            f"/api/combat-designer/ai/generation-runs/{baseline_run_id}"
        ).json()
        revalidation_after = client.get(
            f"/api/combat-designer/ai/generation-runs/{revalidation_run_id}"
        ).json()
        current_draft = client.get(
            f"/api/combat-designer/authoring-drafts/{revalidation_draft['draft_id']}"
        ).json()

    assert len(provider.requests) == 9
    assert baseline_after["provider_transport_budget"]["used"] == 4
    assert baseline_after["audits"] == baseline_history
    assert revalidation_after["provider_transport_budget"]["used"] == 5
    assert revalidation_after["provider_transport_budget"]["remaining"] == 1
    assert revalidation_after["provider_transport_budget"]["responses_received"] == 5
    assert current_draft["revision"] == revalidation_draft["revision"]
    assert _draft_content_fingerprint(current_draft["draft"]) == draft_hash_before_revision


@pytest.mark.parametrize("scope", ["numbers", "constellations"])
def test_confirmed_design_first_run_supports_constellations_and_single_slot_revision(accepted_v6_for_skill_revision, scope):
    from uuid import uuid4

    client, provider, service, _run_url, saved, original = accepted_v6_for_skill_revision
    source_id = uuid4().hex
    with PersistenceUnitOfWork(service.database_path) as unit:
        previous = unit.combat_skillkit_generation_runs.get(original["run_id"])
        record = unit.combat_skillkit_drafts.get(saved["draft_id"])
        payload = copy.deepcopy(record.payload)
        # The numeric continuation contract requires six complete saved constellations.
        if scope == "numbers":
            numeric = CombatAuthoringNumericIRV1.model_validate(payload["numeric"])
            by_id = {item.id: item for item in numeric.constellations}
            filled = []
            for index in range(1, 7):
                item = by_id.get(f"C{index}", AuthoringConstellation(id=f"C{index}"))
                item = item.model_copy(update={
                    "name": item.name or f"合成命座{index}", "effect": item.effect or f"合成机制说明{index}",
                })
                filled.append(item.model_copy(update={
                    "mechanic_binding_fingerprint": combat_designer_module.constellation_mechanic_binding_fingerprint(item),
                }))
            numeric.constellations = filled
            numeric = combat_designer_module._authoring_numeric_with_fixed_constellation_structure(
                numeric, include_r=payload["r_status"] == "DEFINED",
            )
            payload["numeric"] = numeric.model_dump(mode="json")
        payload["design_first_plan"] = {
            "schema_version": "combat_design_first_saved_plan_v1", "source_run_id": source_id,
            "source_fingerprint": previous.source_fingerprint, "original_markdown": "# Plan",
            "reviewed_markdown": "# Plan", "saved_at": previous.created_at, "engineering_status": "NOT_ENGINEERED",
        }
        record = unit.combat_skillkit_drafts.update(
            record.draft_id, record.revision, payload=payload, source_fingerprint=record.source_fingerprint,
        )
        run = unit.combat_skillkit_generation_runs.create(
            source_id, character_id=previous.character_id, source_fingerprint=previous.source_fingerprint,
            brief=previous.brief, character_context=previous.character_context,
            provider=previous.provider, model=previous.model,
            scope=["all", combat_designer_module._PRODUCT_WORKBENCH_SCOPE, combat_designer_module._V6_DESIGN_FIRST_SCOPE],
            base_kit=previous.base_kit, pipeline_version=6,
        )
        unit.combat_skillkit_generation_runs.update(
            source_id, expected_revision=run.revision, status="SUCCEEDED", current_stage="human_review",
            audits=[{"stage": "design_first_review", "outcome": "CONFIRMED", "draft_id": record.draft_id}],
        )

    url = f"/api/combat-designer/ai/generation-runs/{source_id}/authoring-draft"
    current = client.get(url).json()
    assert current["draft_id"] == record.draft_id
    assert current["draft"]["run_id"] == saved["draft"]["run_id"]
    provider.responses.append((json.dumps(_v6_skill_revision_response(current)), "stop"))
    response = client.post(url + "/propose-skill", json=_v6_skill_revision_request(current))
    assert response.status_code == 200, response.text
    proposal = response.json()
    assert proposal["draft_id"] == record.draft_id
    assert proposal["typed_text_review"]["status"] == "PENDING"
    assert len(provider.requests) == 5
    assert client.put(url, json={
        "draft_id": record.draft_id, "expected_revision": record.revision,
        "accepted_skill_proposal_id": proposal["attempt_id"],
    }).status_code == 409
    review = client.post(
        f"{url}/proposals/{proposal['attempt_id']}/typed-review",
        json=_v6_skill_typed_review_request(current, proposal, "MAPPED", typed_mappings=[{
            "claim": "保留结构化效果并调整说明。", "typed_paths": [_v6_first_structured_action_path(proposal["skill"])],
            "evidence": "核对动作与说明。",
        }]),
    )
    assert review.status_code == 200, review.text
    applied = client.put(url, json={
        "draft_id": record.draft_id, "expected_revision": record.revision,
        "accepted_skill_proposal_id": proposal["attempt_id"],
    })
    assert applied.status_code == 200, applied.text
    updated = applied.json()
    assert updated["revision"] == record.revision + 1
    assert updated["draft"]["skills"]["e"] == proposal["skill"]
    assert updated["draft"]["skills"]["q"] == current["draft"]["skills"]["q"]

    # A separately authorized numeric redesign remains on the same saved draft.
    from test_combat_numeric_generation_browser import _numeric_proposal_with_basis
    numeric = copy.deepcopy(updated["draft"]["numeric"])
    numeric["rotations"] = []
    if scope == "numbers":
        numeric["constellations"] = []
        for value in numeric["values"]:
            if value["target_id"].startswith("damage_"):
                curve = [str(Decimal(value["value"]) + index) for index in range(15)]
                value.update(level_values=curve, level_12=curve[11], level_15=curve[14])
        numeric = _numeric_proposal_with_basis(numeric)
    else:
        numeric["values"] = []
        numeric["constellations"] = [
            {"id": item["id"], "name": item["name"], "effect": "" if item["id"] == "C3" else item["effect"]}
            for item in numeric["constellations"]
        ]
        numeric["constellations"][1]["name"] = "合成改名"
    provider.responses.append((json.dumps(numeric), "stop"))
    response = client.post(url + "/propose-numeric", json={
        "expected_revision": updated["revision"], "proposal_scope": scope, "redesign_existing": True,
    })
    assert response.status_code == 200, response.text
    assert len(provider.requests) == 6
    assert client.get(url).json()["revision"] == updated["revision"]


def test_v6_skill_revision_saves_one_slot_and_preserves_original_run(accepted_v6_for_skill_revision):
    client, provider, service, run_url, saved, original_run = accepted_v6_for_skill_revision
    apply_url = f"{run_url}/authoring-draft"
    propose_url = f"{apply_url}/propose-skill"
    scope = _v6_skill_revision_request(saved)
    assert client.post(propose_url, json={**scope, "authorized_provider_call": False}).status_code == 403
    assert client.post(propose_url, json={**scope, "draft_id": "different-draft"}).status_code == 409
    assert len(provider.requests) == 4

    result = _v6_skill_revision_response(saved)
    provider.responses.append((json.dumps(result), "stop"))
    response = client.post(propose_url, json=scope)
    assert response.status_code == 200, response.text
    proposal = response.json()
    assert proposal["draft_id"] == saved["draft_id"]
    assert proposal["slot"] == "e"
    assert proposal["before"] == saved["draft"]["skills"]["e"]
    assert proposal["skill"]["description"] == result["skill"]["description"]
    assert proposal["scope_conflicts"] == []
    request_context = json.loads(provider.requests[-1]["messages"][-1]["content"])
    assert request_context["target_slot"] == "e"
    assert request_context["target_operation"] == "modify"
    assert request_context["instruction"] == scope["instruction"]
    assert request_context["existing_draft"]["skills"]["q"] == saved["draft"]["skills"]["q"]
    assert client.post(propose_url, json=scope).json()["attempt_id"] == proposal["attempt_id"]
    assert len(provider.requests) == 5

    pending_run = client.get(run_url).json()
    pending_proposal = pending_run["authoring_skill_proposals"][0]
    assert pending_proposal["compatibility_status"] == "CURRENT"
    assert pending_proposal["typed_text_review"]["status"] == "PENDING"
    with PersistenceUnitOfWork(service.database_path) as unit:
        debug_run = unit.combat_skillkit_generation_runs.get(original_run["run_id"])
        debug_record = unit.combat_skillkit_drafts.get(saved["draft_id"])
    debug_audit = next(item for item in debug_run.audits if item.get("attempt_id") == proposal["attempt_id"])
    debug_review = debug_audit["typed_text_review"]
    assert pending_proposal["typed_text_review"]["binding_status"] == "CURRENT"
    with PersistenceUnitOfWork(service.database_path) as unit:
        stored = unit.combat_skillkit_drafts.get(saved["draft_id"])
    assert stored.revision == saved["revision"] and stored.payload == saved["draft"]

    acceptance = {
        "draft_id": saved["draft_id"], "expected_revision": saved["revision"],
        "accepted_skill_proposal_id": proposal["attempt_id"],
    }
    unreviewed = client.put(apply_url, json=acceptance)
    assert unreviewed.status_code == 409
    assert "尚未审核" in unreviewed.json()["error"]["message"]
    mapping_path = _v6_first_structured_action_path(proposal["skill"])
    review = client.post(
        f"{apply_url}/proposals/{proposal['attempt_id']}/typed-review",
        json=_v6_skill_typed_review_request(
            saved,
            proposal,
            "MAPPED",
            typed_mappings=[{
                "claim": "保留当前 E 技能的结构化效果，仅修订说明文字。",
                "typed_paths": [mapping_path],
                "evidence": "已对照 E 的 Typed 动作；本次没有增加动作之外的新效果。",
            }],
        ),
    )
    assert review.status_code == 200, review.text
    projected_review = client.get(run_url).json()["authoring_skill_proposals"][0]["typed_text_review"]
    assert projected_review["status"] == "MAPPED"
    assert projected_review["proposal_content_fingerprint"] == proposal["typed_text_review"]["proposal_content_fingerprint"]
    assert "reviewer_identity" not in projected_review
    assert client.put(apply_url, json={**acceptance, "accepted_skill_proposal_id": "f" * 32}).status_code == 409
    applied = client.put(apply_url, json=acceptance)
    assert applied.status_code == 200, applied.text
    assert applied.json()["revision"] == saved["revision"] + 1
    assert client.put(apply_url, json=acceptance).status_code == 409
    with PersistenceUnitOfWork(service.database_path) as unit:
        revised = unit.combat_skillkit_drafts.get(saved["draft_id"])
        run_record = unit.combat_skillkit_generation_runs.get(original_run["run_id"])
    expected = copy.deepcopy(saved["draft"])
    expected["skills"]["e"] = proposal["skill"]
    assert revised.payload == expected
    assert revised.revision == saved["revision"] + 1
    for field in ("core_proposal", "skill_proposal", "numeric_proposal", "final_kit"):
        assert getattr(run_record, field) == original_run[field]
    reloaded = client.get(run_url).json()
    assert reloaded["authoring_skill_proposals"] == []
    applied_audit = next(item for item in run_record.audits if item.get("attempt_id") == proposal["attempt_id"])
    assert applied_audit["typed_text_review"]["status"] == "MAPPED"
    assert applied_audit["proposal_applied"] is True
    assert reloaded["recent_authoring_change"]["before"] == saved["draft"]["skills"]["e"]
    assert reloaded["recent_authoring_change"]["after"] == proposal["skill"]
    assert reloaded["recent_authoring_change"]["typed_text_review"]["status"] == "MAPPED"
    assert reloaded["recent_authoring_change"]["typed_text_review"]["draft_revision"] == saved["revision"]
    assert len(provider.requests) == 5



@pytest.mark.parametrize("review_status", ["UNVERIFIED", "UNSUPPORTED"])
def test_v6_unmapped_real_failure_prose_is_persisted_and_blocks_direct_api_acceptance(
    accepted_v6_for_skill_revision,
    review_status,
):
    client, provider, service, run_url, saved, _ = accepted_v6_for_skill_revision
    apply_url = f"{run_url}/authoring-draft"
    result = _v6_skill_revision_response(saved)
    # Isolate the real 2026-11-19 prose claim while preserving its original Typed actions.
    result["skill"]["description"] = (
        "霜线存续期间再次命中可提前引爆霜线，并返还此次消耗的全部资源。"
    )
    original_actions = copy.deepcopy(saved["draft"]["skills"]["e"]["typed_mechanic"]["actions"])
    provider.responses.append((json.dumps(result, ensure_ascii=False), "stop"))

    proposed = client.post(
        f"{apply_url}/propose-skill",
        json=_v6_skill_revision_request(saved),
    )
    assert proposed.status_code == 200, proposed.text
    proposal = proposed.json()
    assert proposal["scope_conflicts"] == []
    assert proposal["typed_text_review"]["status"] == "PENDING"
    assert proposal["skill"]["typed_mechanic"]["actions"] == original_actions
    acceptance = {
        "draft_id": saved["draft_id"],
        "expected_revision": saved["revision"],
        "accepted_skill_proposal_id": proposal["attempt_id"],
    }
    blocked_pending = client.put(apply_url, json=acceptance)
    assert blocked_pending.status_code == 409
    assert "尚未审核" in blocked_pending.json()["error"]["message"]

    invalid_mapping = client.post(
        f"{apply_url}/proposals/{proposal['attempt_id']}/typed-review",
        json=_v6_skill_typed_review_request(
            saved,
            proposal,
            "MAPPED",
            typed_mappings=[{
                "claim": "霜线期间的二次命中会返还资源。",
                "typed_paths": ["/typed_mechanic/actions/999/kind"],
                "evidence": "用于验证不存在的 Typed 字段不能被人工映射。",
            }],
        ),
    )
    assert invalid_mapping.status_code in {400, 422}
    assert client.get(run_url).json()["authoring_skill_proposals"][0]["typed_text_review"]["status"] == "PENDING"

    rationale = (
        "文案声称二次命中引爆并返还资源，但当前 Typed actions 未声明对应的二次命中触发、引爆效果或资源返还。"
    )
    saved_review = client.post(
        f"{apply_url}/proposals/{proposal['attempt_id']}/typed-review",
        json=_v6_skill_typed_review_request(
            saved, proposal, review_status, rationale=rationale,
        ),
    )
    assert saved_review.status_code == 200, saved_review.text
    refreshed = client.get(run_url).json()
    persisted_review = next(
        item for item in refreshed["authoring_skill_proposals"]
        if item["attempt_id"] == proposal["attempt_id"]
    )["typed_text_review"]
    assert persisted_review["status"] == review_status
    assert persisted_review["rationale"] == rationale
    assert persisted_review["reviewed_at"]
    assert persisted_review["binding_status"] == "CURRENT"
    assert "reviewer_identity" not in persisted_review

    blocked_review = client.put(apply_url, json=acceptance)
    assert blocked_review.status_code == 409
    assert ("未验证" if review_status == "UNVERIFIED" else "不支持") in blocked_review.json()["error"]["message"]
    with PersistenceUnitOfWork(service.database_path) as unit:
        current = unit.combat_skillkit_drafts.get(saved["draft_id"])
        run_record = unit.combat_skillkit_generation_runs.get(run_url.rsplit("/", 1)[-1])
    assert current.revision == saved["revision"]
    assert current.payload == saved["draft"]
    audit = next(item for item in run_record.audits if item.get("attempt_id") == proposal["attempt_id"])
    assert audit.get("proposal_applied") is not True


def test_v6_presentation_only_review_requires_reason_and_persists_before_acceptance(
    accepted_v6_for_skill_revision,
):
    client, provider, service, run_url, saved, _ = accepted_v6_for_skill_revision
    apply_url = f"{run_url}/authoring-draft"
    result = _v6_skill_revision_response(saved)
    result["skill"]["description"] = "挥动时伴随蓝白光效与清脆音效，不改变技能结算。"
    provider.responses.append((json.dumps(result, ensure_ascii=False), "stop"))
    proposed = client.post(apply_url + "/propose-skill", json=_v6_skill_revision_request(saved))
    assert proposed.status_code == 200, proposed.text
    proposal = proposed.json()
    review_url = f"{apply_url}/proposals/{proposal['attempt_id']}/typed-review"
    missing_reason = client.post(review_url, json=_v6_skill_typed_review_request(
        saved, proposal, "PRESENTATION_ONLY", rationale="",
    ))
    assert missing_reason.status_code in {400, 422}
    rationale = "这句只描述视觉光效和音效，不改变触发条件、目标、Resource、State 或结算。"
    reviewed = client.post(review_url, json=_v6_skill_typed_review_request(
        saved, proposal, "PRESENTATION_ONLY", rationale=rationale,
    ))
    assert reviewed.status_code == 200, reviewed.text
    assert reviewed.json()["typed_text_review"]["status"] == "PRESENTATION_ONLY"
    acceptance = {
        "draft_id": saved["draft_id"],
        "expected_revision": saved["revision"],
        "accepted_skill_proposal_id": proposal["attempt_id"],
    }
    applied = client.put(apply_url, json=acceptance)
    assert applied.status_code == 200, applied.text
    with PersistenceUnitOfWork(service.database_path) as unit:
        current = unit.combat_skillkit_drafts.get(saved["draft_id"])
        run_record = unit.combat_skillkit_generation_runs.get(run_url.rsplit("/", 1)[-1])
    assert current.revision == saved["revision"] + 1
    # The human-readable description may change, but PRESENTATION_ONLY must
    # preserve the executable action structure exactly.
    assert (
        current.payload["skills"]["e"]["typed_mechanic"]["actions"]
        == saved["draft"]["skills"]["e"]["typed_mechanic"]["actions"]
    )
    audit = next(item for item in run_record.audits if item.get("attempt_id") == proposal["attempt_id"])
    assert audit["typed_text_review"]["rationale"] == rationale



def test_v6_typed_review_cannot_be_reused_for_a_different_proposal(
    accepted_v6_for_skill_revision,
):
    client, provider, _service, run_url, saved, _ = accepted_v6_for_skill_revision
    apply_url = f"{run_url}/authoring-draft"
    first_result = _v6_skill_revision_response(saved)
    provider.responses.append((json.dumps(first_result, ensure_ascii=False), "stop"))
    first_response = client.post(apply_url + "/propose-skill", json=_v6_skill_revision_request(saved))
    assert first_response.status_code == 200, first_response.text
    first = first_response.json()
    first_mapping = {
        "claim": "保留当前 E 的结构化机制。",
        "typed_paths": [_v6_first_structured_action_path(first["skill"])],
        "evidence": "已核对当前 E 提案的 Typed action。",
    }
    first_review = client.post(
        f"{apply_url}/proposals/{first['attempt_id']}/typed-review",
        json=_v6_skill_typed_review_request(saved, first, "MAPPED", typed_mappings=[first_mapping]),
    )
    assert first_review.status_code == 200, first_review.text

    second_scope = _v6_skill_revision_request(saved)
    second_scope.update(request_id="c" * 32, instruction="第二份独立修订，只改变说明。")
    second_result = _v6_skill_revision_response(saved)
    second_result["skill"]["description"] = "第二份独立修订说明。"
    provider.responses.append((json.dumps(second_result, ensure_ascii=False), "stop"))
    second_response = client.post(apply_url + "/propose-skill", json=second_scope)
    assert second_response.status_code == 200, second_response.text
    second = second_response.json()
    assert second["attempt_id"] != first["attempt_id"]
    stale_review = client.post(
        f"{apply_url}/proposals/{second['attempt_id']}/typed-review",
        json=_v6_skill_typed_review_request(saved, first, "MAPPED", typed_mappings=[first_mapping]),
    )
    assert stale_review.status_code == 409
    current_run = client.get(run_url).json()
    current_review = next(
        item for item in current_run["authoring_skill_proposals"]
        if item["attempt_id"] == second["attempt_id"]
    )["typed_text_review"]
    assert current_review["status"] == "PENDING"
    assert current_review["proposal_id"] == second["attempt_id"]
    assert client.put(apply_url, json={
        "draft_id": saved["draft_id"],
        "expected_revision": saved["revision"],
        "accepted_skill_proposal_id": second["attempt_id"],
    }).status_code == 409


def test_v6_typed_review_content_fingerprint_blocks_mutated_proposal(accepted_v6_for_skill_revision):
    client, provider, service, run_url, saved, _ = accepted_v6_for_skill_revision
    apply_url = f"{run_url}/authoring-draft"
    result = _v6_skill_revision_response(saved)
    provider.responses.append((json.dumps(result, ensure_ascii=False), "stop"))
    response = client.post(apply_url + "/propose-skill", json=_v6_skill_revision_request(saved))
    assert response.status_code == 200, response.text
    proposal = response.json()
    review = client.post(
        f"{apply_url}/proposals/{proposal['attempt_id']}/typed-review",
        json=_v6_skill_typed_review_request(
            saved,
            proposal,
            "MAPPED",
            typed_mappings=[{
                "claim": "保留当前 E 的结构化动作。",
                "typed_paths": [_v6_first_structured_action_path(proposal["skill"])],
                "evidence": "已逐项核对提案中对应 Typed action。",
            }],
        ),
    )
    assert review.status_code == 200, review.text

    # A corrupted/replaced stored payload cannot retain the old approval hash.
    with PersistenceUnitOfWork(service.database_path) as unit:
        run = unit.combat_skillkit_generation_runs.get(run_url.rsplit("/", 1)[-1])
        audits = copy.deepcopy(run.audits)
        audit = next(item for item in audits if item.get("attempt_id") == proposal["attempt_id"])
        audit["proposal_payload"]["description"] = "审核后被替换的提案文本。"
        unit.combat_skillkit_generation_runs.update(
            run.run_id, expected_revision=run.revision, audits=audits,
        )
    blocked = client.put(apply_url, json={
        "draft_id": saved["draft_id"],
        "expected_revision": saved["revision"],
        "accepted_skill_proposal_id": proposal["attempt_id"],
    })
    assert blocked.status_code == 409
    assert "审核结论绑定" in blocked.json()["error"]["message"]
    with PersistenceUnitOfWork(service.database_path) as unit:
        current = unit.combat_skillkit_drafts.get(saved["draft_id"])
    assert current.revision == saved["revision"]
    assert current.payload == saved["draft"]


def test_v6_review_and_draft_edit_race_cannot_apply_a_stale_review(
    accepted_v6_for_skill_revision,
):
    client, provider, service, run_url, saved, _ = accepted_v6_for_skill_revision
    apply_url = f"{run_url}/authoring-draft"
    result = _v6_skill_revision_response(saved)
    provider.responses.append((json.dumps(result, ensure_ascii=False), "stop"))
    response = client.post(apply_url + "/propose-skill", json=_v6_skill_revision_request(saved))
    assert response.status_code == 200, response.text
    proposal = response.json()
    review_body = _v6_skill_typed_review_request(
        saved,
        proposal,
        "MAPPED",
        typed_mappings=[{
            "claim": "保留原有 E 机制。",
            "typed_paths": [_v6_first_structured_action_path(proposal["skill"])],
            "evidence": "已核对当前 Proposal 的 Typed action。",
        }],
    )
    start = threading.Barrier(2)

    def save_review():
        start.wait(timeout=5)
        return client.post(
            f"{apply_url}/proposals/{proposal['attempt_id']}/typed-review",
            json=review_body,
        )

    def edit_draft():
        start.wait(timeout=5)
        with PersistenceUnitOfWork(
            service.database_path,
            transaction_mode="IMMEDIATE",
        ) as unit:
            current = unit.combat_skillkit_drafts.get(saved["draft_id"])
            edited = copy.deepcopy(current.payload)
            edited["creative_brief"] = "审核期间发生的并发草稿编辑。"
            unit.combat_skillkit_drafts.update(
                saved["draft_id"], current.revision,
                payload=edited,
                source_fingerprint=current.source_fingerprint,
            )
            unit.commit()
        return "EDITED"

    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=2) as executor:
        review_future = executor.submit(save_review)
        edit_future = executor.submit(edit_draft)
        review_response = review_future.result(timeout=10)
        assert edit_future.result(timeout=10) == "EDITED"

    assert review_response.status_code in {200, 409}
    apply_response = client.put(apply_url, json={
        "draft_id": saved["draft_id"],
        "expected_revision": saved["revision"],
        "accepted_skill_proposal_id": proposal["attempt_id"],
    })
    assert apply_response.status_code == 409
    with PersistenceUnitOfWork(service.database_path) as unit:
        current = unit.combat_skillkit_drafts.get(saved["draft_id"])
        run_record = unit.combat_skillkit_generation_runs.get(run_url.rsplit("/", 1)[-1])
    assert current.revision == saved["revision"] + 1
    assert current.payload["creative_brief"] == "审核期间发生的并发草稿编辑。"
    audit = next(item for item in run_record.audits if item.get("attempt_id") == proposal["attempt_id"])
    assert audit.get("proposal_applied") is not True


@pytest.mark.parametrize("violation", ["wrong_slot", "support_timing"])
def test_v6_skill_revision_rejects_invalid_provider_output(accepted_v6_for_skill_revision, violation):
    client, provider, service, run_url, saved, original_run = accepted_v6_for_skill_revision
    scope = _v6_skill_revision_request(saved, slot="support")
    result = _v6_skill_revision_response(saved, slot="support")
    if violation == "wrong_slot":
        result["slot"] = "e"
    else:
        result["skill"]["actions"][0]["timing_intent"] = "direct_hit"
    provider.responses.extend([(json.dumps(result), "stop")] * 2)
    response = client.post(f"{run_url}/authoring-draft/propose-skill", json=scope)
    assert response.status_code == 422, response.text
    assert response.json()["error"]["code"] == "COMBAT_AUTHORING_SKILL_PROPOSAL_FAILED"
    assert len(provider.requests) == 6  # Four generation stages, then proposal and one repair.
    with PersistenceUnitOfWork(service.database_path) as unit:
        stored = unit.combat_skillkit_drafts.get(saved["draft_id"])
    assert stored.revision == saved["revision"] and stored.payload == saved["draft"]
    reloaded = client.get(run_url).json()
    assert reloaded["status"] == "SUCCEEDED"
    assert reloaded["skill_proposal"] == original_run["skill_proposal"]
    assert reloaded["authoring_skill_proposals"] == []


@pytest.mark.parametrize("outcome", ["reject", "stale", "numeric_dependency"])
def test_v6_skill_revision_cannot_write_outside_its_review(accepted_v6_for_skill_revision, outcome):
    client, provider, service, run_url, saved, _ = accepted_v6_for_skill_revision
    apply_url = f"{run_url}/authoring-draft"
    slot = "q" if outcome == "numeric_dependency" else "e"
    result = _v6_skill_revision_response(saved, slot=slot)
    if outcome == "numeric_dependency":
        # A legal second damage action needs another Numeric Target. Its value
        # was not part of this request, so the preview cannot be committed.
        damage = next(action for action in result["skill"]["actions"] if action["kind"] == "damage")
        result["skill"]["actions"].append({**damage, "detail": "第二次命中。"})
    provider.responses.append((json.dumps(result), "stop"))
    proposal = client.post(f"{apply_url}/propose-skill", json=_v6_skill_revision_request(saved, slot=slot))
    assert proposal.status_code == 200, proposal.text
    proposal_id = proposal.json()["attempt_id"]

    expected_revision = saved["revision"]
    expected_payload = copy.deepcopy(saved["draft"])
    if outcome == "reject":
        assert client.post(f"{apply_url}/proposals/{proposal_id}/reject").status_code == 200
    elif outcome == "stale":
        expected_payload["creative_brief"] = "保留另一位编辑者的新要求。"
        update = client.put(f"/api/combat-designer/authoring-drafts/{saved['draft_id']}", json={
            "draft": expected_payload, "expected_revision": expected_revision,
        })
        assert update.status_code == 200, update.text
        expected_revision += 1
        pending = client.get(run_url).json()["authoring_skill_proposals"]
        assert pending[0]["compatibility_status"] == "STALE"

    blocked = client.put(apply_url, json={
        "draft_id": saved["draft_id"], "expected_revision": expected_revision,
        "accepted_skill_proposal_id": proposal_id,
    })
    assert blocked.status_code == 409, blocked.text
    if outcome == "numeric_dependency":
        assert "联合设计审核" in blocked.json()["error"]["message"]
    with PersistenceUnitOfWork(service.database_path) as unit:
        stored = unit.combat_skillkit_drafts.get(saved["draft_id"])
    assert stored.revision == expected_revision
    assert stored.payload == expected_payload
    assert len(provider.requests) == 5


def test_v6_skill_revision_prompt_names_verified_shared_state_dependencies(accepted_v6_for_skill_revision):
    client, provider, _service_instance, run_url, saved, _ = accepted_v6_for_skill_revision
    result = _v6_skill_revision_response(saved)
    provider.responses.append((json.dumps(result), "stop"))

    response = client.post(
        f"{run_url}/authoring-draft/propose-skill",
        json=_v6_skill_revision_request(saved),
    )
    assert response.status_code == 200, response.text
    request_context = json.loads(provider.requests[-1]["messages"][-1]["content"])
    dependency_context = request_context["revision_dependency_context"]
    dependencies = {
        item["reference_id"]: item
        for item in dependency_context["protected_dependencies"]
    }

    assert dependencies["frost_line"]["namespace"] == "state"
    assert dependencies["frost_line"]["dependent_skill_slots"] == ["q"]
    assert dependencies["second_beat"]["dependent_skill_slots"] == ["passive"]
    assert dependencies["second_beat"]["target_actions"][0]["kind"] == "state_apply"
    assert dependencies["second_beat"]["dependent_skill_actions"][0]["kind"] == "state_consume"
    assert dependencies["frost_momentum"]["namespace"] == "resource"
    assert dependencies["frost_momentum"]["dependent_skill_slots"] == ["basic_attack", "q"]
    assert "text_typed_alignment_contract" in request_context
    assert "自然语言不会自动增加 Runtime 行为" in request_context["text_typed_alignment_contract"]
    assert response.json()["scope_conflicts"] == []


def test_v6_skill_revision_surfaces_and_blocks_removed_shared_state_action(accepted_v6_for_skill_revision):
    client, provider, service, run_url, saved, _ = accepted_v6_for_skill_revision
    apply_url = f"{run_url}/authoring-draft"
    result = _v6_skill_revision_response(saved)
    result["skill"]["description"] = "霜线存续期间再次命中可以引爆并刷新霜线。"
    result["skill"]["actions"] = [
        action
        for action in result["skill"]["actions"]
        if not (
            action.get("kind") == "state_apply"
            and (action.get("state") or {}).get("id") == "second_beat"
        )
    ]
    provider.responses.append((json.dumps(result), "stop"))

    proposal_response = client.post(
        f"{apply_url}/propose-skill",
        json=_v6_skill_revision_request(saved),
    )
    assert proposal_response.status_code == 200, proposal_response.text
    proposal = proposal_response.json()
    conflict = next(
        item
        for item in proposal["scope_conflicts"]
        if item["reference_id"] == "second_beat"
    )
    assert conflict["dependent_skill_slots"] == ["passive"]
    assert "联合设计审核" in conflict["message"]
    assert "第二拍资格" in conflict["message"]

    pending_run = client.get(run_url).json()
    persisted_proposal = next(
        item for item in pending_run["authoring_skill_proposals"]
        if item["attempt_id"] == proposal["attempt_id"]
    )
    assert persisted_proposal["scope_conflicts"] == proposal["scope_conflicts"]
    blocked = client.put(apply_url, json={
        "draft_id": saved["draft_id"],
        "expected_revision": saved["revision"],
        "accepted_skill_proposal_id": proposal["attempt_id"],
    })
    assert blocked.status_code == 409
    assert "联合设计审核" in blocked.json()["error"]["message"]
    with PersistenceUnitOfWork(service.database_path) as unit:
        unchanged = unit.combat_skillkit_drafts.get(saved["draft_id"])
    assert unchanged.revision == saved["revision"]
    assert unchanged.payload == saved["draft"]


def test_v6_skill_revision_duplicate_saved_state_is_diagnosed_and_repaired_safely(
    accepted_v6_for_skill_revision,
):
    client, provider, service, run_url, saved, _ = accepted_v6_for_skill_revision
    result = _v6_skill_revision_response(saved)
    saved_states = [
        combat_designer_module.TypeAdapter(
            combat_designer_module.StateMechanicIRV2
        ).validate_python(item)
        for item in saved["draft"]["typed_states"]
    ]
    result["state_definitions"] = [
        combat_designer_module._state_mechanic_intent_context(state)
        for state in saved_states
    ]
    existing_state_ids = {state.state_id for state in saved_states}
    assert {item["state"]["id"] for item in result["state_definitions"]} == existing_state_ids
    missing_id_payload = copy.deepcopy(result)
    del missing_id_payload["state_definitions"][0]["state"]["id"]
    with pytest.raises(ValidationError):
        combat_designer_module.CombatAuthoringSkillIntentIRV1.model_validate(missing_id_payload)
    repaired = _v6_skill_revision_response(saved)
    provider.responses.extend([
        (json.dumps(result), "stop"),
        (json.dumps(repaired), "stop"),
    ])

    response = client.post(
        f"{run_url}/authoring-draft/propose-skill",
        json=_v6_skill_revision_request(saved),
    )
    assert response.status_code == 200, response.text
    assert response.json()["provider_call_count"] == 2
    run = client.get(run_url).json()
    failed_attempt = next(
        item for item in run["audits"]
        if item.get("request_id") == "b" * 32
        and item.get("attempt_kind") == "USER_SKILL_PROPOSAL"
    )
    duplicate_error = next(
        item for item in failed_attempt["field_errors"]
        if item["rule_code"] == "MECHANIC_STATE_ID_DUPLICATE"
    )
    assert duplicate_error["field_path"] == "state_definitions[0].state.id"
    assert duplicate_error["actual_type"] == "string"
    assert "已在当前创作草稿中定义" in duplicate_error["message"]

    repair_request = provider.requests[-1]
    repair_text = "\n".join(
        item.get("content", "")
        for item in repair_request.get("messages", [])
        if isinstance(item, dict)
    )
    assert "MECHANIC_STATE_ID_DUPLICATE" in repair_text
    assert "frost_line" in repair_text and "second_beat" in repair_text
    assert "不得重复写入 state_definitions" in repair_text
    with PersistenceUnitOfWork(service.database_path) as unit:
        unchanged = unit.combat_skillkit_drafts.get(saved["draft_id"])
    assert unchanged.revision == saved["revision"]
    assert unchanged.payload == saved["draft"]


def test_v6_typed_skill_reference_index_includes_conditioned_damage_state():
    q_skill = _mechanics_v2().skills["q"]
    damage_index = next(
        index for index, action in enumerate(q_skill.actions)
        if action.kind == "damage"
    )
    actions = list(q_skill.actions)
    actions[damage_index] = actions[damage_index].model_copy(update={
        "condition_state_id": "second_beat",
    })
    skill = SimpleNamespace(
        typed_mechanic=q_skill.model_copy(update={"actions": actions}),
    )

    assert ("state", "second_beat") in typed_skill_references(skill)


def test_legacy_draft_v6_bridge_scopes_skills_and_applies_edited_numeric_value(tmp_path) -> None:
    concept = _concept_v2()
    mechanics = _mechanics_v2()
    initial = _integrated_numeric_proposal(concept, mechanics)
    calibrated = _integrated_numeric_proposal(concept, mechanics, balance_adjustment=Decimal("10"))
    provider = FakeProvider([
        (json.dumps(mechanics.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(initial.model_dump(mode="python"), ensure_ascii=False, default=float), "stop"),
        (json.dumps(calibrated.model_dump(mode="python"), ensure_ascii=False, default=float), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    source = _create_v6_input_draft(service)
    draft_payload = copy.deepcopy(source.payload)
    draft_payload["core_concept"] = concept.model_dump(mode="json")
    draft_payload["numeric"]["values"] = [AuthoringNumericEntry(
        authoring_id="skill_q_cooldown_seconds",
        target_id="skill_q_cooldown_seconds",
        label="历史 Q 冷却",
        value=Decimal("9"),
        unit="seconds",
    ).model_dump(mode="json")]
    with PersistenceUnitOfWork(service.database_path) as unit:
        unit.combat_skillkit_drafts.update(
            source.draft_id,
            source.revision,
            payload=draft_payload,
            source_fingerprint=source.source_fingerprint,
        )
        unit.commit()
        source = unit.combat_skillkit_drafts.get(source.draft_id)

    app = create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)
    bridge = {"allowed_skill_slots": ["basic_attack", "passive", "e", "q"]}
    with TestClient(app) as client:
        accepted_run = _start_v6(
            client,
            source.draft_id,
            source.revision,
            authoring_bridge=bridge,
        )
        run = _poll(client, accepted_run["run_id"])
        assert run["status"] == "SUCCEEDED", json.dumps(run.get("error"), ensure_ascii=False)
        assert run["authoring_bridge"]["allowed_skill_slots"] == ["basic_attack", "passive", "e", "q"]
        assert run["input_authoring_draft"]["numeric_values"][0]["target_id"] == "skill_q_cooldown_seconds"
        assert "skill_q_cooldown_seconds" in run["authoring_bridge"]["preserved_numeric_target_ids"]
        assert "skill_q_cooldown_seconds" not in run["authoring_bridge"]["allowed_numeric_target_ids"]
        assert len(provider.requests) == 3  # Stage A reuses the bound Draft concept without a model call.

        initial_values = run["integrated_numeric_design"]["initial"]["proposal"]["values"]
        edited_target = next(
            item["target_id"] for item in initial_values
            if item["target_id"] == "skill_e_cooldown_seconds"
        )
        base_selection = {
            "mode": "PARTIAL",
            "skill_slots": ["e"],
            "constellation_ids": [],
            "numeric_target_ids": [edited_target],
            "numeric_source_default": "INITIAL",
            "numeric_source_overrides": {},
            "numeric_value_overrides": {edited_target: "4.25"},
            "include_core_concept": False,
            "include_states": True,
        }
        impact = client.post(
            f"/api/combat-designer/ai/generation-runs/{accepted_run['run_id']}/authoring-draft/candidate-impact",
            json={"expected_draft_revision": source.revision, "selection": base_selection},
        )
        assert impact.status_code == 200, impact.text
        assert any(
            item["kind"] == "resource"
            and item["reference_id"] == "frost_momentum"
            and "q" in item["required_slots"]
            for item in impact.json()["dependencies"]
        )
        assert any(
            item["code"] == "V6_SHARED_MECHANIC_DEPENDENCY"
            and "q" in item["required_slots"]
            for item in impact.json()["blockers"]
        )

        out_of_scope = copy.deepcopy(base_selection)
        out_of_scope["skill_slots"] = ["basic_attack", "passive", "e", "q", "support"]
        out_of_scope_response = client.post(
            f"/api/combat-designer/ai/generation-runs/{accepted_run['run_id']}/authoring-draft/candidate-impact",
            json={"expected_draft_revision": source.revision, "selection": out_of_scope},
        )
        assert out_of_scope_response.status_code == 200
        assert any(
            item["code"] == "V6_AUTHORING_BRIDGE_SCOPE_EXCEEDED"
            for item in out_of_scope_response.json()["blockers"]
        )

        base_selection["skill_slots"] = ["basic_attack", "passive", "e", "q"]
        final_impact = client.post(
            f"/api/combat-designer/ai/generation-runs/{accepted_run['run_id']}/authoring-draft/candidate-impact",
            json={"expected_draft_revision": source.revision, "selection": base_selection},
        )
        assert final_impact.status_code == 200, final_impact.text
        assert final_impact.json()["blockers"] == []
        invalid_value_selection = copy.deepcopy(base_selection)
        invalid_value_selection["numeric_value_overrides"] = {edited_target: "-1"}
        invalid_value = client.post(
            f"/api/combat-designer/ai/generation-runs/{accepted_run['run_id']}/authoring-draft/candidate-impact",
            json={"expected_draft_revision": source.revision, "selection": invalid_value_selection},
        )
        assert invalid_value.status_code == 422
        invalid_charge_selection = copy.deepcopy(base_selection)
        charge_target = next(
            item["target_id"] for item in initial_values
            if item["target_id"] == "skill_e_charges"
        )
        invalid_charge_selection["numeric_target_ids"] = [charge_target]
        invalid_charge_selection["numeric_value_overrides"] = {charge_target: "1.5"}
        invalid_charge = client.post(
            f"/api/combat-designer/ai/generation-runs/{accepted_run['run_id']}/authoring-draft/candidate-impact",
            json={"expected_draft_revision": source.revision, "selection": invalid_charge_selection},
        )
        assert invalid_charge.status_code == 422
        applied = client.post(
            f"/api/combat-designer/ai/generation-runs/{accepted_run['run_id']}/authoring-draft/apply-candidate",
            json={"expected_draft_revision": source.revision, "selection": base_selection},
        )
        assert applied.status_code == 200, applied.text
        saved = applied.json()["draft"]
        assert saved["draft_id"] == source.draft_id
        assert saved["revision"] == source.revision + 1
        refreshed_run = client.get(
            f"/api/combat-designer/ai/generation-runs/{accepted_run['run_id']}"
        ).json()
        refreshed_acceptance = next(
            item for item in refreshed_run["audits"]
            if item.get("stage") == "v6_candidate_acceptance"
        )
        assert refreshed_acceptance["selection"]["numeric_value_overrides"] == {edited_target: "4.25"}

    with PersistenceUnitOfWork(service.database_path) as unit:
        saved_row = unit.combat_skillkit_drafts.get(source.draft_id)
        saved_run = unit.combat_skillkit_generation_runs.get(accepted_run["run_id"])
    assert saved_row.payload["skills"]["e"]["typed_mechanic"]["name"] == mechanics.skills["e"].name
    assert saved_row.payload["skills"]["q"]["typed_mechanic"]["name"] == mechanics.skills["q"].name
    saved_numbers = {
        item["target_id"] or item["authoring_id"]: item
        for item in saved_row.payload["numeric"]["values"]
    }
    assert str(saved_numbers[edited_target]["value"]) == "4.25"
    assert saved_numbers[edited_target]["unit"] == "seconds"
    assert saved_numbers[edited_target]["target_id"] == edited_target
    assert saved_numbers["skill_q_cooldown_seconds"]["value"] == "9"
    for slot in ("support",):
        assert saved_row.payload["skills"][slot] == source.payload["skills"][slot]
    acceptance = next(item for item in saved_run.audits if item.get("stage") == "v6_candidate_acceptance")
    assert acceptance["selection"]["numeric_value_overrides"] == {edited_target: "4.25"}


def test_legacy_full_generate_endpoint_uses_integrated_v5_stage_contracts(tmp_path) -> None:
    provider = FakeProvider(_three_stage_responses())
    service, _ = _service(tmp_path, provider)
    app = create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)

    with TestClient(app) as client:
        response = client.post(
            "/api/combat-designer/ai/generate",
            json={"character_id": CHARACTER_ID, "brief": BRIEF, "scope": ["all"]},
        )
        latest_response = client.get(
            "/api/combat-designer/ai/generation-runs/latest",
            params={"character_id": CHARACTER_ID},
        )

    assert response.status_code == 200, response.text
    assert latest_response.status_code == 200, latest_response.text
    latest_run = latest_response.json()
    assert latest_run["pipeline_version"] == 5
    assert len(provider.requests) == 4
    assert [request["response_contract"].name for request in provider.requests] == [
        COMBAT_SKILLKIT_CONCEPT_IR_V2,
        COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
        COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2,
        COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2,
    ]
    assert [request["response_contract"].mode.value for request in provider.requests] == [
        "json_object",
        "json_object",
        "json_object",
        "json_object",
    ]
    assert latest_run["stage_status"]["core_concept"] == "SUCCEEDED"
    assert latest_run["stage_status"]["skill_mechanics"] == "SUCCEEDED"
    assert latest_run["stage_status"]["initial_numeric_design"] == "SUCCEEDED"
    assert latest_run["stage_status"]["numeric_constellations"] == "SUCCEEDED"
    assert all(audit.get("attempt_kind") != "AI_REPAIR" for audit in latest_run["audits"])


def test_historical_v4_full_run_keeps_its_three_stage_contract(tmp_path) -> None:
    provider = FakeProvider(_three_stage_responses())
    service, _ = _service(tmp_path, provider)
    prepared = service._prepare_staged_generation({
        "character_id": CHARACTER_ID,
        "brief": BRIEF,
        "scope": ["all"],
    })
    run_id = "historical-v4-full-run"
    with PersistenceUnitOfWork(service.database_path) as unit:
        unit.combat_skillkit_generation_runs.create(
            run_id,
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

    service._run_staged_generation(
        run_id,
        service._provider_configuration(),
        start_stage="core_concept",
    )
    restored = service.get_ai_generation_run(run_id)

    assert restored["status"] == "SUCCEEDED", restored.get("error")
    assert restored["pipeline_version"] == 4
    assert restored["integrated_numeric_design"] is None
    assert [request["response_contract"].name for request in provider.requests] == [
        COMBAT_SKILLKIT_CONCEPT_IR_V2,
        COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
        COMBAT_SKILLKIT_NUMERIC_IR_V2,
    ]


def test_v5_stage_b_accepts_current_authoring_ir_from_live_provider_adapter(tmp_path) -> None:
    concept = _concept_v2()
    legacy_mechanics = _mechanics_v2().model_dump(mode="json")
    authoring = CombatSkillKitAuthoringIRV1.model_validate({
        "schema_version": COMBAT_SKILLKIT_AUTHORING_IR_V1,
        "skills": legacy_mechanics["skills"],
        "states": legacy_mechanics["states"],
        "mechanism_notes": ["保留 Stage A 玩法意图，执行边界待人工复核。"],
    })
    mechanics = authoring_to_mechanics(authoring)
    numeric = _numeric(concept, mechanics)
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(authoring.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(numeric.model_dump(mode="python"), ensure_ascii=False, default=float), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    app = create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)

    with TestClient(app) as client:
        accepted = _start(client)
        completed = _poll(client, accepted["run_id"])

    assert completed["status"] == "SUCCEEDED", json.dumps(completed.get("error"), ensure_ascii=False)
    assert completed["pipeline_version"] == 5
    assert completed["skill_proposal"]["schema_version"] == COMBAT_SKILLKIT_SKILL_IR_V2
    saved_run = service._load_generation_run(accepted["run_id"])
    stage_b_audit = next(audit for audit in saved_run.audits if audit.get("stage") == "skill_mechanics")
    assert stage_b_audit["source_mechanic_intent_ir"]["schema_version"] == COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1
    assert [request["response_contract"].name for request in provider.requests] == [
        COMBAT_SKILLKIT_CONCEPT_IR_V2,
        COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
        COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2,
        COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2,
    ]
    stage_b_system = provider.requests[1]["messages"][0]["content"]
    schema_text = stage_b_system.split("Authoritative JSON Schema for the root response:\n", 1)[1]
    stage_b_schema_text = json.dumps(json.loads(schema_text))
    assert "machine_event" not in stage_b_schema_text
    assert "reference_id" not in stage_b_schema_text


def test_v5_stage_b_normalizes_saved_normal_attack_alias_without_repair(tmp_path) -> None:
    """The captured DeepSeek response uses normal_attack for the canonical basic_attack slot."""

    concept = _concept_v2()
    mechanics = _mechanics_v2().model_dump(mode="json")
    authoring_payload = {
        "schema_version": COMBAT_SKILLKIT_AUTHORING_IR_V1,
        "skills": mechanics["skills"],
        "states": mechanics["states"],
        "mechanism_notes": [],
    }
    authoring_payload["skills"]["r"] = {"status": "NO_SKILL"}
    authoring_payload["skills"]["normal_attack"] = authoring_payload["skills"].pop("basic_attack")
    expected_authoring = copy.deepcopy(authoring_payload)
    expected_authoring["skills"]["basic_attack"] = expected_authoring["skills"].pop("normal_attack")
    authoring = CombatSkillKitAuthoringIRV1.model_validate(expected_authoring)
    normalized_mechanics = authoring_to_mechanics(authoring)
    numeric = _numeric(concept, normalized_mechanics)
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(authoring_payload, ensure_ascii=False), "stop"),
        (json.dumps(numeric.model_dump(mode="python"), ensure_ascii=False, default=float), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    app = create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)

    with TestClient(app) as client:
        accepted = _start(client)
        completed = _poll(client, accepted["run_id"])

    assert completed["status"] == "SUCCEEDED", json.dumps(completed.get("error"), ensure_ascii=False)
    assert completed["stage_status"]["core_concept"] == "SUCCEEDED"
    assert completed["stage_status"]["skill_mechanics"] == "SUCCEEDED"
    assert completed["skill_proposal"]["skills"]["basic_attack"]
    assert completed["skill_proposal"]["skills"]["r"]["status"] == "NO_SKILL"
    assert len(provider.requests) == 4
    assert all(audit.get("attempt_kind") != "AI_REPAIR" for audit in completed["audits"])
    stage_b_system = provider.requests[1]["messages"][0]["content"]
    assert "不得用 normal_attack 替代 basic_attack" in stage_b_system
    schema_text = stage_b_system.split("Authoritative JSON Schema for the root response:\n", 1)[1]
    schema = json.loads(schema_text)
    assert schema["properties"]["skills"]["propertyNames"]["enum"] == [
        "basic_attack", "passive", "e", "q", "support", "r"
    ]


def test_stage_b_auto_repair_receives_precise_missing_slot_and_succeeds(tmp_path) -> None:
    concept = _concept_v2()
    incomplete = _authoring_ir_v1_payload()
    incomplete["skills"].pop("support")
    complete = _authoring_ir_v1_payload()
    canonical_authoring = CombatSkillKitAuthoringIRV1.model_validate(complete)
    mechanics = authoring_to_mechanics(canonical_authoring)
    numeric = _numeric(concept, mechanics)
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(incomplete, ensure_ascii=False), "stop"),
        (json.dumps(complete, ensure_ascii=False), "stop"),
        (json.dumps(numeric.model_dump(mode="python"), ensure_ascii=False, default=float), "stop"),
    ])
    service, _ = _service(tmp_path, provider)

    with TestClient(
        create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)
    ) as client:
        accepted = _start(client)
        completed = _poll(client, accepted["run_id"])

    assert completed["status"] == "SUCCEEDED", completed.get("error")
    assert completed["core_proposal"] == concept.model_dump(mode="json")
    assert completed["stage_status"]["core_concept"] == "SUCCEEDED"
    assert [request["response_contract"].name for request in provider.requests] == [
        COMBAT_SKILLKIT_CONCEPT_IR_V2,
        COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
        COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
        COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2,
        COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2,
    ]
    repair_payload = json.loads(provider.requests[2]["messages"][-1]["content"])["bounded_stage_repair"]
    assert repair_payload["response_contract"] == COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1
    assert repair_payload["validation_paths"] == ["skills.support"]
    assert repair_payload["validation_errors"][0]["field_path"] == "skills.support"
    assert "deterministically_normalized_candidate" not in repair_payload
    assert any(audit.get("automatic_repair_status") == "SUCCEEDED" for audit in completed["audits"])
    # A parsed baseline permits exactly one scoped correction. A truncated
    # baseline must stop before this provider sequence (covered separately).
    attempts = _provider_call_audits(completed)
    assert completed["resume_count"] == 0
    assert completed["skill_proposal"]["schema_version"] == "combat_skillkit_skill_ir_v2"
    assert [item["stage"] for item in attempts] == [
        "core_concept", "skill_mechanics", "skill_mechanics",
        "initial_numeric_design", "numeric_constellations",
    ]
    assert attempts[2]["attempt_kind"] == "AI_REPAIR"
    assert attempts[2]["automatic_repair_status"] == "SUCCEEDED"
    assert [request["max_output_tokens"] for request in provider.requests] == [3072, 8192, 8192, 8192, 8192]
    assert completed["provider_transport_budget"]["used"] == len(provider.requests) == 5
    assert completed["provider_transport_budget"]["remaining"] == 1
    assert completed["provider_transport_budget"]["responses_received"] == 5


def test_stage_b_auto_repair_failure_keeps_saved_core_and_exact_slot_diagnostic(tmp_path) -> None:
    concept = _concept_v2()
    incomplete = _authoring_ir_v1_payload()
    incomplete["skills"].pop("support")
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(incomplete, ensure_ascii=False), "stop"),
        (json.dumps(incomplete, ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)

    with TestClient(
        create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)
    ) as client:
        accepted = _start(client)
        failed = _poll(client, accepted["run_id"])

    assert failed["status"] == "FAILED"
    assert failed["persisted_status"] == "FAILED"
    assert failed["effective_status"] == "FAILED"
    assert failed["status_evidence"]["source"] == "DATABASE"
    assert failed["status_evidence"]["confidence"] == "AUTHORITATIVE"
    assert failed["current_stage"] == "skill_mechanics"
    assert failed["core_proposal"] == concept.model_dump(mode="json")
    assert failed["stage_status"]["core_concept"] == "SUCCEEDED"
    assert failed["error"]["details"]["field_paths"] == ["skills.support"]
    assert failed["error"]["details"]["field_errors"][0]["rule_code"] == "SKILL_SLOT_REQUIRED"
    assert failed["error"]["details"]["repair_field_errors"][0]["field_path"] == "skills.support"
    assert [request["response_contract"].name for request in provider.requests] == [
        COMBAT_SKILLKIT_CONCEPT_IR_V2,
        COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
        COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
    ]


def test_resumed_stage_b_after_completed_auto_repair_reaches_failed_terminal_state(tmp_path) -> None:
    """A completed earlier repair must not make a later failed resume look active forever."""

    invalid_support = _legacy_mechanics_as_intent(_authoring_ir_v1_payload())
    invalid_support["skills"]["support"]["activation_cost_mode"] = "FREE"
    # A single cost can now be recovered locally. Competing cost modes must
    # still exercise the bounded model repair and explicit resume path.
    invalid_support["skills"]["support"]["numeric_fields"] = ["cooldown_seconds", "charges"]
    # Keep the actual Support defect. A new error on an unrelated passive
    # must not replace the diagnosed field or invalidate the saved passive.
    invalid_resumed_output = copy.deepcopy(invalid_support)
    invalid_resumed_output["skills"]["passive"]["actions"][0]["kind_note"] = "未知字段"
    concept = _concept_v2()
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(invalid_support, ensure_ascii=False), "stop"),
        (json.dumps(invalid_support, ensure_ascii=False), "stop"),
        (json.dumps(invalid_resumed_output, ensure_ascii=False), "stop"),
    ])
    service, _adapter = _service(tmp_path, provider)
    draft_record = _create_v6_input_draft(service)
    submitted_futures = []
    original_submit = service._submit_generation_worker

    def capture_future(run_id, configured_provider, *, start_stage):
        future = original_submit(run_id, configured_provider, start_stage=start_stage)
        submitted_futures.append(future)
        return future

    service._submit_generation_worker = capture_future
    app = create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)

    with TestClient(app) as client:
        started = _start_v6(client, draft_record.draft_id, draft_record.revision)
        first_failure = _poll(client, started["run_id"])
        assert first_failure["status"] == "FAILED"
        assert first_failure["audits"][-1]["attempt_kind"] == "AI_REPAIR"
        assert first_failure["audits"][-1]["attempt_state"] == "COMPLETED"
        assert first_failure["error"]["details"]["field_paths"] == ["skills.support"]
        assert "无消耗" in first_failure["error"]["details"]["field_errors"][0]["message"]
        assert first_failure["error"]["details"]["field_errors"][0]["rule_code"] == "FREE_ACTIVATION_CONFLICT"
        assert first_failure["error"]["details"]["automatic_repair_status"] == "FAILED"
        assert "无消耗" in first_failure["error"]["details"]["repair_field_errors"][0]["message"]
        repair_payload = json.loads(provider.requests[2]["messages"][-1]["content"])["bounded_stage_repair"]
        assert repair_payload["validation_paths"] == ["skills.support"]
        assert "无消耗" in repair_payload["validation_errors"][0]["message"]
        support_repair = next(
            item for item in repair_payload["field_repairs"]
            if item.get("rule_code") == "FREE_ACTIVATION_CONFLICT"
        )
        assert support_repair["activation_cost_evidence"]["numeric_fields"] == ["cooldown_seconds", "charges"]
        assert "不得删除有效数值目标" in support_repair["activation_cost_evidence"]["repair_guidance"]
        assert any(
            "首轮校验可能在结构错误处提前停止" in instruction
            for instruction in repair_payload["repair_instructions"]
        )

        resumed_response = client.post(
            f"/api/combat-designer/ai/generation-runs/{started['run_id']}/resume"
        )
        assert resumed_response.status_code == 202, resumed_response.text
        submitted_futures[-1].result(timeout=5)
        resumed = client.get(
            f"/api/combat-designer/ai/generation-runs/{started['run_id']}"
        ).json()

    assert resumed["status"] == "FAILED"
    assert resumed["stage_status"]["skill_mechanics"] == "FAILED"
    assert resumed["error"]["details"]["automatic_repair_status"] == "NOT_ATTEMPTED"
    assert resumed["error"]["details"]["automatic_repair_reason"] == "STAGE_REPAIR_LIMIT_REACHED"
    assert resumed["error"]["reason_code"] == "STAGE_RESPONSE_SCHEMA_INVALID"
    assert resumed["provider_transport_budget"]["remaining"] == 2
    assert resumed["resume_available"] is True
    assert resumed["failure_summary"]["category"] == "MECHANISM_CONTRACT_INVALID"
    assert "还剩 2 次" in resumed["failure_summary"]["reason"]
    assert "bounded_stage_repair" in json.loads(provider.requests[-1]["messages"][-1]["content"])
    resumed_attempts = [
        item for item in resumed["audits"]
        if item.get("stage") == "skill_mechanics" and item.get("attempt_kind") == "USER_RESUME"
    ]
    assert len(resumed_attempts) == 1
    assert resumed_attempts[0]["attempt_state"] == "COMPLETED"
    assert resumed_attempts[0]["attempt_index"] == 3
    assert resumed_attempts[0]["provider_call_status"] == "RESPONSE_RECEIVED"
    assert invalid_resumed_output["skills"]["passive"]["actions"][0]["kind"] == "state_consume"
    assert resumed_attempts[0]["field_paths"] == ["skills.support"]
    saved_response = service.response_artifact_store.load(
        resumed["error"]["details"]["diagnostic_artifact_id"], expected_run_id=started["run_id"],
    )
    assert "kind_note" not in saved_response["structured_output"]["skills"]["passive"]["actions"][0]
    previous_failure_snapshots = [
        item for item in resumed["audits"]
        if item.get("attempt_kind") == "RESUME_SOURCE_FAILURE"
    ]
    assert len(previous_failure_snapshots) == 1
    assert "attempt_id" not in previous_failure_snapshots[0]
    assert previous_failure_snapshots[0]["provider_call_status"] == "NOT_CALLED"
    assert previous_failure_snapshots[0]["automatic_repair_status"] == "FAILED"
    assert "无消耗" in previous_failure_snapshots[0]["field_errors"][0]["message"]
    assert len(provider.requests) == 4
    with PersistenceUnitOfWork(service.database_path) as unit:
        after_draft = unit.combat_skillkit_drafts.get(draft_record.draft_id)
    assert after_draft.revision == draft_record.revision
    assert after_draft.payload == draft_record.payload


def test_auto_repair_scope_is_checked_when_repair_still_fails_validation(tmp_path) -> None:
    """A later semantic failure must not hide unrelated edits made by Repair."""

    initial = _legacy_mechanics_as_intent(_authoring_ir_v1_payload())
    initial["skills"]["support"]["activation_cost_mode"] = "FREE"
    initial["skills"]["support"]["numeric_fields"] = ["cooldown_seconds", "charges"]
    initial["skills"]["basic_attack"]["actions"][1]["kind_note_ignored"] = "legacy extra"
    initial["skills"]["passive"]["actions"][0]["kind_placeholder"] = "legacy extra"
    initial["mechanism_notes"] = ["保留的资源消耗设计"]
    e_skill = initial["skills"]["e"]
    damage = copy.deepcopy(e_skill["actions"][0])
    damage["timing_intent"] = "state_consumed"
    damage.pop("condition_state", None)
    e_skill["actions"] = e_skill["actions"][1:]
    e_skill["modes"] = [{
        "name": "提前结算",
        "condition": "消耗资源后结算伤害",
        "actions": [damage],
        "numeric_fields": [],
    }]

    repaired = copy.deepcopy(initial)
    repaired["skills"]["support"]["activation_cost_mode"] = "COOLDOWN"
    repaired["skills"]["basic_attack"]["actions"][1].pop("kind_note_ignored")
    repaired["skills"]["passive"]["actions"][0].pop("kind_placeholder")
    repaired["mechanism_notes"][0] = "Repair 未授权改写的资源机制"

    provider = FakeProvider([
        (json.dumps(_concept_v2().model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(initial, ensure_ascii=False), "stop"),
        (json.dumps(repaired, ensure_ascii=False), "stop"),
    ])
    service, _adapter = _service(tmp_path, provider)
    draft_record = _create_v6_input_draft(service)
    app = create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)

    with TestClient(app) as client:
        started = _start_v6(client, draft_record.draft_id, draft_record.revision)
        result = _poll(client, started["run_id"])

    assert result["status"] == "FAILED"
    assert result["persisted_status"] == "FAILED"
    assert "skills.support" in result["error"]["details"]["field_paths"]
    assert "skills.e.modes[0].actions[0].timing_intent" in result["error"]["details"]["field_paths"]
    assert "skills.e.modes[0].actions[0].condition_state.id" in result["error"]["details"]["field_paths"]
    partial = result["error"]["details"]["partial_semantic_diagnostics"]
    assert partial["status"] == "PARTIAL"
    assert "e" in partial["validated_skill_slots"]
    repair_payload = json.loads(provider.requests[2]["messages"][-1]["content"])["bounded_stage_repair"]
    repair_e_errors = [
        item for item in repair_payload["validation_errors"]
        if item.get("diagnostic_source") == "PARTIAL_TYPED_SUBSTRUCTURE_VALIDATION"
    ]
    assert {item["rule_code"] for item in repair_e_errors} >= {
        "ACTION_EVENT_UNSUPPORTED",
        "STATE_CONSUMPTION_PRECONDITION_REQUIRED",
    }
    assert "field_errors" not in repair_payload["partial_semantic_diagnostics"]
    assert repair_payload["partial_semantic_diagnostics"]["status"] == "PARTIAL"
    assert len([
        item for item in repair_payload["validation_errors"]
        if item.get("rule_code") == "ACTION_EVENT_UNSUPPORTED"
    ]) == 1
    repair_failure = result["error"]["details"]["repair_failure"]
    assert "skills.e.modes[0].actions[0].timing_intent" in repair_failure["field_paths"]
    assert repair_failure["repair_scope_status"] == "FAILED"
    assert repair_failure["repair_scope_violations"] == [
        "skills.basic_attack.actions[1].kind_note_ignored",
        "skills.passive.actions[0].kind_placeholder",
        "mechanism_notes[0]",
    ]
    assert len(provider.requests) == 3

    with PersistenceUnitOfWork(service.database_path) as unit:
        saved_draft = unit.combat_skillkit_drafts.get(draft_record.draft_id)
    assert saved_draft.revision == draft_record.revision
    assert saved_draft.payload == draft_record.payload


def test_unhandled_generation_future_exception_converges_run_to_failed(tmp_path, monkeypatch) -> None:
    import web.services.combat_designer as combat_designer_module

    provider = FakeProvider([])
    service, _adapter = _service(tmp_path, provider)
    diagnostic_path = tmp_path / "diagnostics" / "combat-generation-worker-errors.jsonl"
    monkeypatch.setattr(
        combat_designer_module,
        "_generation_worker_diagnostic_path",
        lambda: diagnostic_path,
        raising=False,
    )
    submitted_futures = []
    original_submit = service._submit_generation_worker
    original_completed = service._generation_worker_completed
    worker_finalized = threading.Event()

    def capture_future(run_id, configured_provider, *, start_stage):
        future = original_submit(run_id, configured_provider, start_stage=start_stage)
        submitted_futures.append(future)
        return future

    def observe_worker_completion(run_id, future):
        original_completed(run_id, future)
        worker_finalized.set()

    def fail_worker(run_id, _provider, *, start_stage):
        service._set_stage_running(run_id, start_stage)
        raise RuntimeError("private failure text must not be persisted")

    service._submit_generation_worker = capture_future
    service._run_staged_generation = fail_worker
    monkeypatch.setattr(service, "_generation_worker_completed", observe_worker_completion)
    started = service.start_ai_generation({
        "character_id": CHARACTER_ID,
        "brief": BRIEF,
        "scope": ["all"],
    })
    with pytest.raises(RuntimeError):
        submitted_futures[-1].result(timeout=5)

    # Future.result() can raise before the callback finishes writing the sidecar.
    assert worker_finalized.wait(timeout=5), "generation worker completion callback did not finish"
    failed = service.get_ai_generation_run(started["run_id"])
    assert failed["status"] == "FAILED"
    assert failed["error"]["details"]["reason_code"] == "UNHANDLED_GENERATION_WORKER_EXCEPTION"
    assert failed["error"]["details"]["exception_type"] == "RuntimeError"
    diagnostic = json.loads(diagnostic_path.read_text(encoding="utf-8").splitlines()[-1])
    assert diagnostic["run_id"] == started["run_id"]
    assert diagnostic["terminal_state_persisted"] is True
    assert diagnostic["terminal_status"] == "FAILED"
    assert "private failure text" not in diagnostic_path.read_text(encoding="utf-8")
    assert provider.requests == []


def test_worker_submission_failure_releases_capacity_and_fails_run(tmp_path, monkeypatch) -> None:
    provider = FakeProvider([])
    service, _adapter = _service(tmp_path, provider)

    def fail_submission(*_args, **_kwargs):
        raise ValueError("injected submission failure")

    monkeypatch.setattr(service, "_submit_generation_worker", fail_submission)
    with pytest.raises(WebApplicationError) as error:
        service.start_ai_generation({
            "character_id": CHARACTER_ID,
            "brief": BRIEF,
            "scope": ["all"],
        })

    assert error.value.code == "COMBAT_SKILLKIT_WORKER_UNAVAILABLE"
    assert error.value.details["exception_type"] == "ValueError"
    assert "injected submission failure" not in str(error.value)
    with PersistenceUnitOfWork(service.database_path) as unit:
        records = unit.combat_skillkit_generation_runs.list_for_character(CHARACTER_ID)
    assert len(records) == 1
    failed = service.get_ai_generation_run(records[0].run_id)
    assert failed["status"] == "FAILED"
    assert failed["error"]["reason_code"] == "GENERATION_WORKER_SUBMISSION_FAILED"
    assert provider.requests == []
    assert service._generation_scheduler.try_reserve()
    service._generation_scheduler.release_reservation()


def test_terminal_state_write_failure_has_redacted_independent_record(tmp_path, monkeypatch) -> None:
    import web.services.combat_designer as combat_designer_module

    provider = FakeProvider([])
    service, _adapter = _service(tmp_path, provider)
    diagnostic_path = tmp_path / "diagnostics" / "combat-generation-worker-errors.jsonl"
    monkeypatch.setattr(
        combat_designer_module,
        "_generation_worker_diagnostic_path",
        lambda: diagnostic_path,
        raising=False,
    )
    terminal_record_directory = tmp_path / "diagnostics" / "terminal-status"
    monkeypatch.setattr(
        combat_designer_module,
        "_generation_terminal_status_diagnostic_path",
        lambda run_id: terminal_record_directory / f"{run_id}.json",
        raising=False,
    )
    submitted_futures = []
    original_submit = service._submit_generation_worker

    def capture_future(run_id, configured_provider, *, start_stage):
        future = original_submit(run_id, configured_provider, start_stage=start_stage)
        submitted_futures.append(future)
        return future

    def fail_worker(run_id, _provider, *, start_stage):
        service._set_stage_running(run_id, start_stage)
        raise RuntimeError("private worker failure")

    def fail_terminal_write(*_args, **_kwargs):
        raise sqlite3.OperationalError("private database error")

    service._submit_generation_worker = capture_future
    service._run_staged_generation = fail_worker
    service._persist_run_failure = fail_terminal_write
    app = create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)
    with TestClient(app) as client:
        started = service.start_ai_generation({
            "character_id": CHARACTER_ID,
            "brief": BRIEF,
            "scope": ["all"],
        })
        with pytest.raises(RuntimeError):
            submitted_futures[-1].result(timeout=5)

        deadline = time.monotonic() + 5
        while not diagnostic_path.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        terminal_record_path = terminal_record_directory / f"{started['run_id']}.json"
        stored_before_get = service._load_generation_run(started["run_id"])
        before_revision = stored_before_get.revision
        before_audits = json.dumps(stored_before_get.audits, sort_keys=True)
        read_only_watch = sqlite3.connect(str(tmp_path / "studio.sqlite3"), timeout=5)
        database_version_before_get = read_only_watch.execute("PRAGMA data_version").fetchone()[0]
        other_run_path = terminal_record_directory / "another-run.json"
        other_run_path.write_bytes(terminal_record_path.read_bytes())
        other_run = SimpleNamespace(**{**vars(stored_before_get), "run_id": "another-run"})
        other_run_projection = combat_designer_module._generation_run_status_projection(other_run)
        revision_changed_run = SimpleNamespace(**{
            **vars(stored_before_get),
            "revision": stored_before_get.revision + 1,
        })
        revision_changed_projection = combat_designer_module._generation_run_status_projection(
            revision_changed_run
        )
        still_running = client.get(
            f"/api/combat-designer/ai/generation-runs/{started['run_id']}"
        ).json()
        database_version_after_get = read_only_watch.execute("PRAGMA data_version").fetchone()[0]
        read_only_watch.close()
        stored_after_get = service._load_generation_run(started["run_id"])
        terminal_record_path = terminal_record_directory / f"{started['run_id']}.json"
        valid_terminal_record = terminal_record_path.read_bytes()

        attempt_mismatch_record = json.loads(valid_terminal_record.decode("utf-8"))
        attempt_mismatch_record["provider_attempt_id"] = "b" * 32
        terminal_record_path.write_text(json.dumps(attempt_mismatch_record), encoding="utf-8")
        attempt_mismatch = client.get(
            f"/api/combat-designer/ai/generation-runs/{started['run_id']}"
        ).json()
        terminal_record_path.write_bytes(valid_terminal_record)

        terminal_record_path.unlink()
        missing_evidence = client.get(
            f"/api/combat-designer/ai/generation-runs/{started['run_id']}"
        ).json()
        terminal_record_path.write_text("{broken", encoding="utf-8")
        corrupt_evidence = client.get(
            f"/api/combat-designer/ai/generation-runs/{started['run_id']}"
        ).json()
        terminal_record_path.write_bytes(valid_terminal_record)

    assert still_running["persisted_status"] == "RUNNING"
    assert still_running["effective_status"] == "INTERRUPTED_UNKNOWN"
    assert still_running["status"] == "INTERRUPTED_UNKNOWN"
    assert still_running["stage_status"]["core_concept"] == "INTERRUPTED_UNKNOWN"
    assert still_running["persisted_stage_status"]["core_concept"] == "RUNNING"
    evidence = still_running["status_evidence"]
    assert evidence["source"] == "TERMINAL_WRITE_DIAGNOSTIC"
    assert evidence["confidence"] == "VERIFIED"
    assert evidence["database_terminal_state_exists"] is False
    assert evidence["persisted_status"] == "RUNNING"
    assert evidence["persisted_revision"] == before_revision
    assert stored_after_get.revision == before_revision
    assert json.dumps(stored_after_get.audits, sort_keys=True) == before_audits
    assert database_version_after_get == database_version_before_get
    assert other_run_projection["effective_status"] == "RUNNING"
    assert other_run_projection["status_evidence"]["diagnostic_status"] == "INVALID"
    assert revision_changed_projection["effective_status"] == "RUNNING"
    assert revision_changed_projection["status_evidence"]["diagnostic_status"] == "STALE"
    assert attempt_mismatch["effective_status"] == "RUNNING"
    assert attempt_mismatch["status_evidence"]["diagnostic_status"] == "STALE"
    assert missing_evidence["persisted_status"] == "RUNNING"
    assert missing_evidence["effective_status"] == "RUNNING"
    assert missing_evidence["status_evidence"]["diagnostic_status"] == "MISSING"
    assert missing_evidence["status_evidence"]["confidence"] == "PERSISTED_ONLY"
    assert corrupt_evidence["persisted_status"] == "RUNNING"
    assert corrupt_evidence["effective_status"] == "RUNNING"
    assert corrupt_evidence["status_evidence"]["diagnostic_status"] == "INVALID"
    assert corrupt_evidence["status_evidence"]["confidence"] == "UNCONFIRMED"
    terminal_record = json.loads(
        (terminal_record_directory / f"{started['run_id']}.json").read_text(encoding="utf-8")
    )
    record = json.loads(diagnostic_path.read_text(encoding="utf-8").splitlines()[-1])
    assert record["run_id"] == started["run_id"]
    assert record["terminal_state_persisted"] is False
    assert record["terminal_write_exception_type"] == "OperationalError"
    assert record["status_evidence_persisted"] is True
    assert terminal_record["run_id"] == started["run_id"]
    assert terminal_record["persisted_status"] == "RUNNING"
    assert terminal_record["persisted_revision"] == before_revision
    assert terminal_record["terminal_write_attempt_id"] == record["diagnostic_reference"]
    assert evidence["terminal_failure_diagnostic"]["diagnostic_reference"] == record["diagnostic_reference"]
    text = diagnostic_path.read_text(encoding="utf-8")
    assert "private worker failure" not in text
    assert "private database error" not in text
    assert provider.requests == []

    restarted_service, restarted_adapter = _service(tmp_path, FakeProvider([]))
    assert restarted_adapter is not None
    with TestClient(
        create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=restarted_service)
    ) as restarted_client:
        after_process_restart = restarted_client.get(
            f"/api/combat-designer/ai/generation-runs/{started['run_id']}"
        ).json()
    assert after_process_restart["persisted_status"] == "INTERRUPTED_UNKNOWN"
    assert after_process_restart["effective_status"] == "INTERRUPTED_UNKNOWN"
    assert after_process_restart["status"] == "INTERRUPTED_UNKNOWN"
    assert after_process_restart["status_evidence"]["source"] == "DATABASE"
    assert after_process_restart["status_evidence"]["confidence"] == "AUTHORITATIVE"
    assert after_process_restart["status_evidence"]["diagnostic_status"] == "SUPERSEDED_BY_DATABASE_TERMINAL"
    assert provider.requests == []


def test_terminal_failure_does_not_overwrite_succeeded_run(tmp_path, monkeypatch) -> None:
    import web.services.combat_designer as combat_designer_module

    provider = FakeProvider(_three_stage_responses())
    service, _adapter = _service(tmp_path, provider)
    terminal_record_directory = tmp_path / "diagnostics" / "terminal-status"
    monkeypatch.setattr(
        combat_designer_module,
        "_generation_terminal_status_diagnostic_path",
        lambda run_id: terminal_record_directory / f"{run_id}.json",
        raising=False,
    )
    with TestClient(
        create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)
    ) as client:
        started = _start(client)
        succeeded = _poll(client, started["run_id"])

    assert succeeded["status"] == "SUCCEEDED"
    assert succeeded["persisted_status"] == "SUCCEEDED"
    assert succeeded["effective_status"] == "SUCCEEDED"
    service._persist_run_failure(
        succeeded["run_id"],
        stage="skill_mechanics",
        code="COMBAT_SKILLKIT_GENERATION_INTERNAL_ERROR",
        message="synthetic late worker error",
        details={"exception_type": "RuntimeError", "reason_code": "LATE_WORKER_ERROR"},
        reason_code="LATE_WORKER_ERROR",
    )
    after = service.get_ai_generation_run(succeeded["run_id"])
    assert after["status"] == "SUCCEEDED"
    assert after["persisted_status"] == "SUCCEEDED"
    assert after["effective_status"] == "SUCCEEDED"
    assert after["status_evidence"]["confidence"] == "AUTHORITATIVE"
    assert after["error"] is None
    assert after["revision"] == succeeded["revision"]

    stale_record = {
        "schema_version": "combat-generation-terminal-status/1",
        "run_id": succeeded["run_id"],
        "diagnostic_reference": "a" * 32,
        "terminal_write_attempt_id": "a" * 32,
        "provider_attempt_id": None,
        "stage": "core_concept",
        "reason_code": "UNHANDLED_GENERATION_WORKER_EXCEPTION",
        "persisted_status": "RUNNING",
        "persisted_revision": max(0, succeeded["revision"] - 1),
        "persisted_updated_at": "older-row",
        "terminalization_outcome": "TERMINAL_WRITE_FAILED",
        "terminal_status": "UNKNOWN",
        "effective_status": "INTERRUPTED_UNKNOWN",
        "terminal_state_persisted": False,
        "worker_exception_type": "RuntimeError",
        "terminal_write_exception_type": "OperationalError",
        "created_at": "2026-11-16T00:00:00+00:00",
    }
    terminal_record_path = terminal_record_directory / f"{succeeded['run_id']}.json"
    terminal_record_path.parent.mkdir(parents=True, exist_ok=True)
    terminal_record_path.write_text(json.dumps(stale_record), encoding="utf-8")
    after_old_unknown = service.get_ai_generation_run(succeeded["run_id"])
    assert after_old_unknown["persisted_status"] == "SUCCEEDED"
    assert after_old_unknown["effective_status"] == "SUCCEEDED"
    assert after_old_unknown["status"] == "SUCCEEDED"
    assert after_old_unknown["status_evidence"]["source"] == "DATABASE"
    assert after_old_unknown["status_evidence"]["diagnostic_status"] == "SUPERSEDED_BY_DATABASE_TERMINAL"
    assert after_old_unknown["revision"] == succeeded["revision"]


def test_sqlite_lock_terminal_write_failure_is_visible_after_database_recovers(tmp_path, monkeypatch) -> None:
    import web.services.combat_designer as combat_designer_module

    provider = FakeProvider([])
    service, _adapter = _service(tmp_path, provider)
    diagnostic_path = tmp_path / "diagnostics" / "combat-generation-worker-errors.jsonl"
    terminal_record_directory = tmp_path / "diagnostics" / "terminal-status"
    monkeypatch.setattr(
        combat_designer_module,
        "_generation_worker_diagnostic_path",
        lambda: diagnostic_path,
        raising=False,
    )
    monkeypatch.setattr(
        combat_designer_module,
        "_generation_terminal_status_diagnostic_path",
        lambda run_id: terminal_record_directory / f"{run_id}.json",
        raising=False,
    )
    original_uow = combat_designer_module.PersistenceUnitOfWork

    def zero_timeout_uow(database_path, **kwargs):
        kwargs["busy_timeout_ms"] = 0
        return original_uow(database_path, **kwargs)

    monkeypatch.setattr(combat_designer_module, "PersistenceUnitOfWork", zero_timeout_uow)
    worker_stage_running = threading.Event()
    allow_worker_failure = threading.Event()
    submitted_futures = []
    original_submit = service._submit_generation_worker

    def capture_future(run_id, configured_provider, *, start_stage):
        future = original_submit(run_id, configured_provider, start_stage=start_stage)
        submitted_futures.append(future)
        return future

    def fail_after_lock(run_id, _provider, *, start_stage):
        service._set_stage_running(run_id, start_stage)
        worker_stage_running.set()
        if not allow_worker_failure.wait(timeout=5):
            raise TimeoutError("test did not release the worker")
        raise RuntimeError("private worker failure")

    service._submit_generation_worker = capture_future
    service._run_staged_generation = fail_after_lock
    app = create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)
    with TestClient(app) as client:
        started = service.start_ai_generation({
            "character_id": CHARACTER_ID,
            "brief": BRIEF,
            "scope": ["all"],
        })
        assert worker_stage_running.wait(timeout=5)
        lock_connection = sqlite3.connect(str(tmp_path / "studio.sqlite3"), timeout=0, isolation_level=None)
        try:
            lock_connection.execute("BEGIN IMMEDIATE")
            allow_worker_failure.set()
            with pytest.raises(RuntimeError):
                submitted_futures[-1].result(timeout=5)
            deadline = time.monotonic() + 5
            terminal_record_path = terminal_record_directory / f"{started['run_id']}.json"
            while not terminal_record_path.exists() and time.monotonic() < deadline:
                time.sleep(0.01)
        finally:
            allow_worker_failure.set()
            lock_connection.rollback()
            lock_connection.close()

        persisted_while_locked = service._load_generation_run(started["run_id"])
        visible_after_unlock = client.get(
            f"/api/combat-designer/ai/generation-runs/{started['run_id']}"
        ).json()

    assert terminal_record_path.exists()
    assert persisted_while_locked.status == "RUNNING"
    assert visible_after_unlock["persisted_status"] == "RUNNING"
    assert visible_after_unlock["effective_status"] == "INTERRUPTED_UNKNOWN"
    assert visible_after_unlock["status_evidence"]["confidence"] == "VERIFIED"
    assert visible_after_unlock["status_evidence"]["terminal_failure_diagnostic"]["terminal_write_exception_type"] in {
        "OperationalError",
        "PersistenceWriteConflictError",
    }
    assert provider.requests == []


def test_unavailable_terminal_diagnostic_does_not_fabricate_interrupted_status(tmp_path, monkeypatch) -> None:
    import web.services.combat_designer as combat_designer_module

    provider = FakeProvider([])
    service, _adapter = _service(tmp_path, provider)
    diagnostic_path = tmp_path / "diagnostics" / "combat-generation-worker-errors.jsonl"
    unwritable_status_path = tmp_path / "diagnostics" / "terminal-status-directory"
    unwritable_status_path.mkdir(parents=True)
    monkeypatch.setattr(
        combat_designer_module,
        "_generation_worker_diagnostic_path",
        lambda: diagnostic_path,
        raising=False,
    )
    monkeypatch.setattr(
        combat_designer_module,
        "_generation_terminal_status_diagnostic_path",
        lambda _run_id: unwritable_status_path,
        raising=False,
    )
    submitted_futures = []
    original_submit = service._submit_generation_worker

    def capture_future(run_id, configured_provider, *, start_stage):
        future = original_submit(run_id, configured_provider, start_stage=start_stage)
        submitted_futures.append(future)
        return future

    def fail_worker(run_id, _provider, *, start_stage):
        service._set_stage_running(run_id, start_stage)
        raise RuntimeError("private worker failure")

    def fail_terminal_write(*_args, **_kwargs):
        raise sqlite3.OperationalError("private database error")

    service._submit_generation_worker = capture_future
    service._run_staged_generation = fail_worker
    service._persist_run_failure = fail_terminal_write
    app = create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)
    with TestClient(app) as client:
        started = service.start_ai_generation({
            "character_id": CHARACTER_ID,
            "brief": BRIEF,
            "scope": ["all"],
        })
        with pytest.raises(RuntimeError):
            submitted_futures[-1].result(timeout=5)
        deadline = time.monotonic() + 5
        while not diagnostic_path.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        visible = client.get(
            f"/api/combat-designer/ai/generation-runs/{started['run_id']}"
        ).json()

    independent_record = json.loads(diagnostic_path.read_text(encoding="utf-8").splitlines()[-1])
    assert independent_record["terminalization_outcome"] == "TERMINAL_WRITE_FAILED"
    assert independent_record["terminal_state_persisted"] is False
    assert independent_record["status_evidence_persisted"] is False
    assert visible["persisted_status"] == "RUNNING"
    assert visible["effective_status"] == "RUNNING"
    assert visible["status"] == "RUNNING"
    assert visible["status_evidence"]["confidence"] == "UNCONFIRMED"
    assert visible["status_evidence"]["diagnostic_status"] == "INVALID"
    assert provider.requests == []


def test_offline_replay_accepts_saved_authoring_ir_v1_and_merges_only_missing_slot(tmp_path) -> None:
    response = _authoring_ir_v1_payload()
    response["skills"]["normal_attack"] = response["skills"].pop("basic_attack")
    provider = FakeProvider([])
    service, adapter = _service(tmp_path, provider)
    formal_before = copy.deepcopy(adapter.get_character(CHARACTER_ID).kit)
    run_id = "saved-v1-stage-b-replay"
    _prepared, core, _artifact_id = _seed_failed_stage_b_run(
        service,
        run_id,
        response,
        save_artifact=True,
        save_draft=True,
    )
    app = create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)

    with TestClient(app, client=("127.0.0.1", 8000)) as client:
        draft_before = client.get(
            f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft"
        ).json()
        replay = client.post(
            f"/api/combat-designer/ai/generation-runs/{run_id}/replay-stage",
            json={"stage": "skill_mechanics"},
        )
        draft_after = client.get(
            f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft"
        ).json()

    assert replay.status_code == 200, replay.text
    recovered = replay.json()
    assert recovered["core_proposal"] == core
    assert recovered["stage_status"]["skill_mechanics"] == "SUCCEEDED"
    assert recovered["skill_proposal"]["skills"]["basic_attack"]
    assert recovered["error"]["details"]["offline_replay_status"] == "SUCCEEDED"
    assert recovered["error"]["details"]["offline_replay_provider_call_status"] == "NOT_CALLED"
    normalization_operations = recovered["error"]["details"]["normalization_operations"]
    assert any(
        operation.get("rule") == "NORMAL_ATTACK_SLOT_ALIAS"
        for operation in normalization_operations
    ), normalization_operations
    assert draft_before["revision"] == 1
    assert "skills.basic_attack" in [item["field_path"] for item in draft_before["validation"]["issues"]]
    assert draft_after["revision"] == 2
    assert "basic_attack" in draft_after["draft"]["skills"]
    assert draft_after["draft"]["skills"]["q"]["description"] == "受控测试中已保存的 Q 编辑。"
    replayed_issue_paths = {item["field_path"] for item in draft_after["validation"]["issues"]}
    assert "skills.basic_attack" not in replayed_issue_paths
    assert "skills.support" not in replayed_issue_paths
    assert any(path.startswith("numeric.constellations[") for path in replayed_issue_paths)
    assert "skills.basic_attack" not in [item["field_path"] for item in draft_after["validation"]["issues"]]
    assert adapter.get_character(CHARACTER_ID).kit == formal_before
    assert provider.requests == []


def test_resume_configuration_failure_restores_original_error(tmp_path, monkeypatch) -> None:
    fake_provider = FakeProvider([])
    service, _adapter = _service(tmp_path, fake_provider)
    run_id = "resume-provider-configuration-failure"
    _seed_failed_stage_b_run(
        service,
        run_id,
        _authoring_ir_v1_payload(),
        save_artifact=False,
        save_draft=False,
    )
    original_error = service.get_ai_generation_run(run_id)["error"]

    def unavailable_provider():
        raise WebApplicationError(
            "LLM_PROVIDER_UNCONFIGURED",
            "合成测试中的 Provider 不可用。",
            status_code=503,
            stage="ai_configuration",
            retryable=False,
        )

    monkeypatch.setattr(service, "_provider_configuration", unavailable_provider)
    with pytest.raises(WebApplicationError) as error:
        service.resume_ai_generation_run(run_id)
    assert error.value.code == "LLM_PROVIDER_UNCONFIGURED"

    restored = service.get_ai_generation_run(run_id)
    assert restored["status"] == "FAILED"
    assert restored["resume_count"] == 0
    assert restored["error"] == original_error
    assert any(item.get("attempt_kind") == "RESUME_SOURCE_FAILURE" for item in restored["audits"])
    assert fake_provider.requests == []
    assert service._generation_scheduler.try_reserve()
    service._generation_scheduler.release_reservation()


def test_resume_stage_b_uses_saved_core_without_repeating_stage_a(tmp_path) -> None:
    concept = _concept_v2()
    response = _authoring_ir_v1_payload()
    response["skills"]["normal_attack"] = response["skills"].pop("basic_attack")
    expected_authoring = copy.deepcopy(response)
    expected_authoring["skills"]["basic_attack"] = expected_authoring["skills"].pop("normal_attack")
    mechanics = authoring_to_mechanics(CombatSkillKitAuthoringIRV1.model_validate(expected_authoring))
    numeric = _numeric(concept, mechanics)
    provider = FakeProvider([
        (json.dumps(response, ensure_ascii=False), "stop"),
        (json.dumps(numeric.model_dump(mode="python"), ensure_ascii=False, default=float), "stop"),
    ])
    service, _adapter = _service(tmp_path, provider)
    run_id = "resume-only-stage-b"
    _seed_failed_stage_b_run(
        service,
        run_id,
        response,
        save_artifact=False,
        save_draft=False,
    )
    with PersistenceUnitOfWork(service.database_path) as unit:
        saved = unit.combat_skillkit_generation_runs.get(run_id)
        prior_repair = {**saved.audits[-1], "attempt_id": "saved-failed-repair", "attempt_kind": "AI_REPAIR", "attempt_index": 2}
        unit.combat_skillkit_generation_runs.update(run_id, expected_revision=saved.revision, audits=[*saved.audits, prior_repair])

    with TestClient(
        create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)
    ) as client:
        resumed = client.post(f"/api/combat-designer/ai/generation-runs/{run_id}/resume")
        assert resumed.status_code == 202, resumed.text
        completed = _poll(client, run_id)

    assert completed["status"] == "SUCCEEDED", completed.get("error")
    assert [request["response_contract"].name for request in provider.requests] == [
        COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
        COMBAT_SKILLKIT_NUMERIC_IR_V2,
    ]
    assert completed["core_proposal"] == concept.model_dump(mode="json")
    assert completed["stage_status"]["core_concept"] == "SUCCEEDED"


def test_staged_prompts_share_player_effect_and_mechanism_quality_contract(tmp_path) -> None:
    provider = FakeProvider(_three_stage_responses())
    service, _ = _service(tmp_path, provider)
    app = create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)

    with TestClient(app) as client:
        accepted = _start(client)
        result = _poll(client, accepted["run_id"])

    assert result["status"] == "SUCCEEDED", result.get("error")
    stage_system_contracts = [request["messages"][0]["content"] for request in provider.requests]
    assert all("玩家可见效果" in contract for contract in stage_system_contracts)
    assert all("策划理由" in contract for contract in stage_system_contracts)
    assert "状态或资源必须能追溯到定义、触发、变化及结束方式" in stage_system_contracts[1]
    assert "当当前任务包含 C1–C6 时，必须引用当前技能组中真实存在的技能或机制" in stage_system_contracts[2]
    assert "含糊描述" in stage_system_contracts[2]


def test_stage_c_digest_contains_the_actual_current_skill_explanations() -> None:
    mechanics = _mechanics_v2()
    digest = _skill_mechanics_digest(mechanics)

    for slot, skill in mechanics.skills.items():
        digest_skill = digest["skills"][slot]
        assert digest_skill["description"] == skill.description
        assert digest_skill["trigger"] == skill.trigger
        for action, digest_action in zip(skill.actions, digest_skill["actions"], strict=True):
            assert digest_action["detail"] == action.detail


def test_scoped_skillkit_schema_mismatch_repairs_once_through_live_provider_adapter(tmp_path) -> None:
    provider = FakeProvider([])
    adapter = LocalCombatWorldAdapter(root=_world_root(tmp_path))
    service, adapter = _service(tmp_path, provider, adapter=adapter)
    character_id = "char_kinetic"
    current = adapter.get_character(character_id)
    original_kit = copy.deepcopy(current.kit)
    stage_a_shaped_output = {
        "core_mechanic": "以冰晶标记串联两拍爆发。",
        "normal_rotation": "普攻后接 E。",
        "advanced_rotation": "E 标记后接 Q。",
        "design_tradeoffs": "牺牲常驻伤害换取爆发窗口。",
    }
    corrected_kit = copy.deepcopy(original_kit)
    corrected_kit["skills"]["q"]["description"] = "在合法窗口内收束冰晶标记。"
    provider.responses = [
        (json.dumps(stage_a_shaped_output, ensure_ascii=False), "stop"),
        (json.dumps(corrected_kit, ensure_ascii=False), "stop"),
    ]
    app = create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)

    with TestClient(app) as client:
        response = client.post(
            "/api/combat-designer/ai/generate",
            json={
                "character_id": character_id,
                "brief": "只修改 Q 描述，保留其他技能内容。",
                "scope": ["skills.q"],
            },
        )

    assert response.status_code == 200, response.text
    result = response.json()
    assert result["kit"]["skills"]["q"]["description"] == corrected_kit["skills"]["q"]["description"]
    assert result["kit"]["skills"]["e"] == original_kit["skills"]["e"]
    assert result["kit"]["skills"]["passive"] == original_kit["skills"]["passive"]
    assert result["kit"]["constellations"] == original_kit["constellations"]
    assert result["provider_audit"]["automatic_repair_status"] == "SUCCEEDED"
    assert result["provider_audit"]["automatic_repair_attempts"] == 1
    assert result["provider_audit"]["model_invocation_count"] == 2
    assert result["provider_audit"]["provider_attempt_count"] == 2
    assert result["provider_audit"]["usage"] == {
        "input_tokens": 2500,
        "output_tokens": 1200,
        "total_tokens": 3700,
    }
    assert adapter.get_character(character_id).kit == original_kit
    assert len(provider.requests) == 2
    assert all(request["response_contract"].name == "combat_skillkit_v2" for request in provider.requests)
    assert all(request["response_contract"].mode.value == "json_object" for request in provider.requests)
    for request in provider.requests:
        system_message = request["messages"][0]["content"]
        assert "玩家可见效果文本" in system_message
        assert "策划理由" in system_message
        schema_text = system_message.split(
            "Authoritative JSON Schema for the root response:\n", 1
        )[1]
        assert "schema_version" in json.loads(schema_text)["required"]
    repair_payload = json.loads(provider.requests[1]["messages"][-1]["content"])
    bounded_repair = repair_payload["bounded_skillkit_repair"]
    assert bounded_repair["response_contract"] == "combat_skillkit_v2"
    assert bounded_repair["original_proposal"] == stage_a_shaped_output
    assert "schema_version" in {item["field_path"] for item in bounded_repair["field_errors"]}
    assert bounded_repair["requested_scope"] == ["skills.q"]
    assert bounded_repair["completed_stage_context"]["stages_completed"] == []


def test_failed_scoped_skillkit_repair_is_bounded_and_keeps_current_draft(tmp_path) -> None:
    invalid_output = {
        "core_mechanic": "错误阶段的提案。",
        "normal_rotation": "普攻。",
        "advanced_rotation": "E 后 Q。",
        "design_tradeoffs": "保留创意。",
    }
    provider = FakeProvider([
        (json.dumps(invalid_output, ensure_ascii=False), "stop"),
        (json.dumps(invalid_output, ensure_ascii=False), "stop"),
    ])
    service, adapter = _service(tmp_path, provider)
    original_kit = copy.deepcopy(adapter.get_character(CHARACTER_ID).kit)
    app = create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)

    with TestClient(app) as client:
        response = client.post(
            "/api/combat-designer/ai/generate",
            json={
                "character_id": CHARACTER_ID,
                "brief": "只修改 Q 描述。",
                "scope": ["skills.q"],
            },
        )

    assert response.status_code == 502
    error = response.json()["error"]
    assert error["details"]["reason_code"] == "SKILLKIT_SCHEMA_VALIDATION_FAILED"
    assert error["details"]["automatic_repair_status"] == "FAILED"
    assert error["details"]["automatic_repair_attempts"] == 1
    assert error["details"]["automatic_repair_reason"] == "RESPONSE_STILL_INVALID"
    assert error["details"]["repair_failure"]["reason_code"] == "SKILLKIT_SCHEMA_VALIDATION_FAILED"
    assert len(provider.requests) == 2
    assert len(error["audit"]["model_invocations"]) == 2
    assert adapter.get_character(CHARACTER_ID).kit == original_kit


def test_skill_stage_truncation_preserves_concept_without_unverifiable_repair(tmp_path) -> None:
    concept = _concept_v2()
    skill_payload = _skill_payload(concept)
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        ('{"schema_version":"combat_skillkit_skill_ir_v1",', "length"),
        (json.dumps(skill_payload, ensure_ascii=False), "stop"),
        (json.dumps(_numeric_payload(concept, _mechanics_v2()), ensure_ascii=False, default=float), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    app = create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)
    with TestClient(app, client=("127.0.0.1", 8000)) as client:
        accepted = _start(client)
        completed = _poll(client, accepted["run_id"])

    assert completed["status"] == "FAILED"
    assert completed["resume_count"] == 0
    assert completed["core_proposal"] == concept.model_dump(mode="json")
    assert completed["skill_proposal"] is None
    assert completed["numeric_proposal"] is None
    assert completed["error"]["code"] == "COMBAT_SKILLKIT_AI_OUTPUT_TRUNCATED"
    details = completed["error"]["details"]
    assert details["reason_code"] == "OUTPUT_TRUNCATED"
    assert details["automatic_repair_status"] == "NOT_ATTEMPTED"
    assert details["automatic_repair_reason"] == "REPAIR_SCOPE_UNVERIFIABLE"
    assert details["diagnostic_artifact_status"] == "AVAILABLE"
    assert len(provider.requests) == completed["provider_transport_budget"]["used"] == 2
    call_audits = _provider_call_audits(completed)
    assert [audit["stage"] for audit in call_audits] == ["core_concept", "skill_mechanics"]
    assert call_audits[1]["finish_reason"] == "length"
    assert call_audits[1]["repair_reason"] == "OUTPUT_TRUNCATED"
    assert all(item["attempt_kind"] != "AI_REPAIR" for item in call_audits)
    assert [request["max_output_tokens"] for request in provider.requests] == [3072, 8192]


def test_skill_stage_cross_field_errors_are_explained_without_persisting_model_values(tmp_path) -> None:
    concept = _concept_v2()
    mechanics = _mechanics_v2().model_dump(mode="python")
    mechanics["skills"]["passive"]["actions"][0]["unit"] = "percent_atk"
    mechanics["states"][0]["expires_on"] = "离场后结束"
    mechanics["states"][1].pop("expires_on")
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(mechanics, ensure_ascii=False), "stop"),
        (json.dumps(mechanics, ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)

    with TestClient(
        create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service),
        client=("127.0.0.1", 8000),
    ) as client:
        accepted = _start(client)
        failed = _poll(client, accepted["run_id"])
        replay = client.post(
            f"/api/combat-designer/ai/generation-runs/{accepted['run_id']}/replay-stage",
            json={"stage": "skill_mechanics"},
        )
        replayed = replay.json()

    assert failed["status"] == "FAILED"
    assert failed["stage_status"]["core_concept"] == "SUCCEEDED"
    assert failed["stage_status"]["skill_mechanics"] == "FAILED"
    assert failed["core_proposal"] == concept.model_dump(mode="json")
    assert failed["skill_proposal"] is None
    assert len(provider.requests) == 3
    call_audits = _provider_call_audits(failed)
    assert [audit["stage"] for audit in call_audits] == [
        "core_concept", "skill_mechanics", "skill_mechanics"
    ]
    assert call_audits[2]["attempt_kind"] == "AI_REPAIR"
    assert failed["error"]["details"]["automatic_repair_status"] == "FAILED"

    errors = {item["field_path"]: item for item in failed["error"]["details"]["field_errors"]}
    assert errors["skills.passive.actions[0].state_consume.unit"]["rule_code"] == "FIELD_NOT_ALLOWED"
    assert errors["states[0].timed.expires_on"]["rule_code"] == "FIELD_NOT_ALLOWED"
    assert errors["states[1].event_bound.expires_on"]["rule_code"] == "FIELD_REQUIRED"
    assert all(item["automatic_repair"] == "ATTEMPTED_FAILED" for item in errors.values())
    assert all(item["repairability"] == "NOT_ASSESSED" for item in errors.values())
    assert "离场后结束" not in json.dumps(failed["error"], ensure_ascii=False)
    assert "percent_atk" not in json.dumps(failed["error"], ensure_ascii=False)
    assert replay.status_code == 200
    assert replayed["error"]["details"]["offline_replay_status"] == "FAILED"
    assert replayed["error"]["details"]["offline_replay_provider_call_status"] == "NOT_CALLED"
    assert len(provider.requests) == 3


def test_missing_support_is_completed_by_one_ai_repair_and_reaches_the_editor(tmp_path) -> None:
    concept = _concept_v2()
    invalid_mechanics = _mechanics_v2().model_dump(mode="python")
    invalid_mechanics["skills"]["support"]["actions"] = []
    invalid_mechanics["skills"]["support"]["modes"] = []
    repaired_mechanics = _mechanics_v2()
    numeric = _numeric(concept, repaired_mechanics)
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(invalid_mechanics, ensure_ascii=False), "stop"),
        (json.dumps(repaired_mechanics.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(numeric.model_dump(mode="python"), ensure_ascii=False, default=float), "stop"),
    ])
    service, _ = _service(tmp_path, provider)

    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        accepted = _start(client)
        completed = _poll(client, accepted["run_id"])

    assert completed["status"] == "SUCCEEDED"
    assert completed["core_proposal"] == concept.model_dump(mode="json")
    assert completed["skill_proposal"]["skills"]["support"]["actions"]
    assert completed["final_kit"]["skills"]["support"]["status"] == "DEFINED"
    assert len(provider.requests) == 5
    repair_request = json.dumps(provider.requests[2], ensure_ascii=False)
    assert "玩家可见效果文本" in provider.requests[2]["messages"][0]["content"]
    assert "skills.support" in repair_request
    assert "DEFINED_SKILL_MECHANIC_REQUIRED" in repair_request
    assert "空白模板" in repair_request


def test_auto_repair_cannot_rewrite_unrelated_valid_skills_to_pass(tmp_path) -> None:
    concept = _concept_v2()
    invalid_mechanics = _mechanics_v2().model_dump(mode="python")
    invalid_mechanics["skills"]["support"]["actions"] = []
    invalid_mechanics["skills"]["support"]["modes"] = []
    repaired_mechanics = _mechanics_v2().model_dump(mode="python")
    repaired_mechanics["skills"]["basic_attack"]["name"] = "自动纠错擅自改名"
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(invalid_mechanics, ensure_ascii=False), "stop"),
        (json.dumps(repaired_mechanics, ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)

    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        accepted = _start(client)
        failed = _poll(client, accepted["run_id"])

    assert failed["status"] == "FAILED"
    assert failed["core_proposal"] == concept.model_dump(mode="json")
    assert failed["skill_proposal"] is None
    assert failed["error"]["details"]["automatic_repair_status"] == "FAILED"
    assert failed["error"]["details"]["repair_failure"]["code"] == "COMBAT_SKILLKIT_AUTO_REPAIR_SCOPE_VIOLATION"
    assert "skills.basic_attack.name" in failed["error"]["details"]["repair_failure"]["field_paths"]
    assert failed["error"]["details"]["repair_field_errors"][0]["rule_code"] == "VALID_CONTENT_CHANGED"
    assert _provider_call_audits(failed)[2]["validation_result"] == "FAIL"
    # The repaired response is structurally valid. Offline replay must not
    # let that fact undo the prior refusal to rewrite the basic attack.
    replayed = service.replay_stage_response(accepted["run_id"], "skill_mechanics")
    assert replayed["skill_proposal"] is None
    assert replayed["error"]["details"]["offline_replay_status"] == "FAILED"
    assert replayed["current_stage"] == "skill_mechanics"
    assert len(provider.requests) == 3


def test_shared_feature_binding_repair_keeps_each_feature_and_never_claims_execution(tmp_path) -> None:
    concept_payload = _concept_v2().model_dump(mode="python")
    concept_payload["core_mechanic"]["mechanic_features"] = [
        "state_lifecycle", "explicit_reaction"
    ]
    concept = type(_concept_v2()).model_validate(concept_payload)
    invalid_mechanics = _mechanics_v2().model_dump(mode="python")
    repaired_mechanics = _mechanics_v2().model_dump(mode="python")

    def add_shared_binding_candidate(payload: dict, *, expectation_ids: tuple[str, str]) -> None:
        payload["mechanic_program"] = {
            "schema_version": "generic_mechanic_proposal_v1",
            "states": [{"state_id": "marked", "state_type": "boolean"}],
            "parameters": [],
            "rules": [{
                "rule_id": "clear_mark",
                "event_type": "direct_hit",
                "operations": [{
                    "operation_id": "clear",
                    "operation": "state_clear",
                    "state_id": "marked",
                }],
            }],
            "capability_gaps": [],
            "represented_feature_ids": [],
            "feature_bindings": [
                {
                    "feature_id": "state_lifecycle",
                    "rule_id": "clear_mark",
                    "operation_ids": ["clear"],
                    "acceptance_expectation_ids": [expectation_ids[0]] if expectation_ids[0] else [],
                },
                {
                    "feature_id": "explicit_reaction",
                    "rule_id": "clear_mark",
                    "operation_ids": ["clear"],
                    "acceptance_expectation_ids": [expectation_ids[1]] if expectation_ids[1] else [],
                },
            ],
        }

    add_shared_binding_candidate(invalid_mechanics, expectation_ids=("", ""))
    add_shared_binding_candidate(
        repaired_mechanics,
        expectation_ids=("state_cleared_once", "reaction_gate_applied"),
    )
    repaired_proposal = CombatSkillKitMechanicIRV2.model_validate(repaired_mechanics)
    numeric = _numeric(concept, repaired_proposal)
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(invalid_mechanics, ensure_ascii=False), "stop"),
        (json.dumps(repaired_mechanics, ensure_ascii=False), "stop"),
        (json.dumps(numeric.model_dump(mode="python"), ensure_ascii=False, default=float), "stop"),
    ])
    service, _ = _service(tmp_path, provider)

    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        accepted = _start(client)
        completed = _poll(client, accepted["run_id"])

    assert completed["status"] == "SUCCEEDED"
    bindings = completed["skill_proposal"]["mechanic_program"]["feature_bindings"]
    assert [item["feature_id"] for item in bindings] == [
        "state_lifecycle", "explicit_reaction"
    ]
    assert bindings[0]["operation_ids"] == bindings[1]["operation_ids"] == ["clear"]
    assert bindings[0]["acceptance_expectation_ids"] != bindings[1]["acceptance_expectation_ids"]
    assert completed["final_kit"]["validation_metadata"]["mechanism_verification"]["status"] != "MECHANISM_VERIFIED"
    assert _provider_call_audits(completed)[2]["attempt_kind"] == "AI_REPAIR"
    repair_request = json.dumps(provider.requests[2], ensure_ascii=False)
    assert "SHARED_OPERATION_EXPECTATION_IDS_REQUIRED" in repair_request
    assert "事件轨迹" in repair_request


def test_deterministic_stage_b_normalization_passes_without_ai_repair(tmp_path) -> None:
    mechanics_payload, concept = _stage_b_payload_with_grammar_drift()
    mechanics = CombatSkillKitMechanicIRV2.model_validate(
        normalize_stage_b_response_v2(mechanics_payload, concept)[0]
    )
    numeric = _numeric(concept, mechanics)
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(mechanics_payload, ensure_ascii=False), "stop"),
        (json.dumps(numeric.model_dump(mode="python"), ensure_ascii=False, default=float), "stop"),
    ])
    service, _ = _service(tmp_path, provider)

    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        accepted = _start(client)
        completed = _poll(client, accepted["run_id"])

    assert completed["status"] == "SUCCEEDED"
    call_audits = _provider_call_audits(completed)
    assert call_audits[1]["normalization_operations"]
    assert call_audits[1]["attempt_kind"] == "INITIAL_GENERATION"
    assert not any(audit.get("attempt_kind") == "AI_REPAIR" for audit in call_audits)
    assert len(provider.requests) == 4


def test_worst_case_generation_uses_at_most_six_calls_and_two_per_stage(tmp_path) -> None:
    concept = _concept_v2()
    invalid_concept = concept.model_dump(mode="python")
    invalid_concept["core_mechanic"].pop("name")
    mechanics = _mechanics_v2()
    invalid_mechanics = mechanics.model_dump(mode="python")
    invalid_mechanics["skills"]["support"]["actions"] = []
    invalid_mechanics["skills"]["support"]["modes"] = []
    numeric = _numeric(concept, mechanics)
    provider = FakeProvider([
        (json.dumps(invalid_concept, ensure_ascii=False), "stop"),
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(invalid_mechanics, ensure_ascii=False), "stop"),
        (json.dumps(mechanics.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(numeric.model_dump(mode="python"), ensure_ascii=False, default=float), "stop"),
    ])
    service, _ = _service(tmp_path, provider)

    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        accepted = _start(client)
        completed = _poll(client, accepted["run_id"])

    assert completed["status"] == "SUCCEEDED"
    assert completed["max_provider_calls"] == 6
    assert len(provider.requests) == 6
    assert [request["max_output_tokens"] for request in provider.requests] == [
        3072, 3072, 8192, 8192, 8192, 8192
    ]
    for stage in ("core_concept", "skill_mechanics"):
        stage_audits = [audit for audit in completed["audits"] if audit["stage"] == stage]
        assert len(stage_audits) == 2
        assert [audit["attempt_kind"] for audit in stage_audits] == [
            "INITIAL_GENERATION", "AI_REPAIR"
        ]
        assert all(audit["provider"] == "deepseek" for audit in stage_audits)
        assert all(audit["model"] == "deepseek-flash" for audit in stage_audits)
    assert len([audit for audit in completed["audits"] if audit["stage"] == "initial_numeric_design"]) == 1
    assert len([audit for audit in completed["audits"] if audit["stage"] == "numeric_constellations"]) == 1


def test_deterministic_or_provider_internal_failures_do_not_get_an_ai_repair_call(
    tmp_path,
    monkeypatch,
) -> None:
    provider = FakeProvider([])
    service, _ = _service(tmp_path, provider)
    prepared = service._prepare_staged_generation({
        "character_id": CHARACTER_ID,
        "brief": BRIEF,
        "scope": ["all"],
    })
    with PersistenceUnitOfWork(tmp_path / "studio.sqlite3") as unit:
        unit.combat_skillkit_generation_runs.create(
            "legacy-v3-run",
            character_id=CHARACTER_ID,
            source_fingerprint=prepared["source_fingerprint"],
            brief=BRIEF,
            character_context=prepared["character_context"],
            provider="deepseek",
            model="deepseek-flash",
            scope=["all"],
            base_kit=prepared["current_kit"],
            pipeline_version=3,
        )
        unit.combat_skillkit_generation_runs.update(
            "legacy-v3-run",
            status="RUNNING",
            current_stage="core_concept",
        )
    run = service._load_generation_run("legacy-v3-run")
    prompt = service._build_stage_a_prompt(run)
    failure = _StagedGenerationFailure(
        code="COMBAT_SKILLKIT_AI_OUTPUT_TRUNCATED",
        message="safe test failure",
        stage="core_concept",
        reason_code="OUTPUT_TRUNCATED",
        details={
            "failure_category": "response_truncated",
            "reason_code": "OUTPUT_TRUNCATED",
        },
        audit={"stage": "core_concept", "provider_call_status": "RESPONSE_RECEIVED"},
    )

    def fail_without_call(*_args, **_kwargs):
        raise failure

    monkeypatch.setattr(service, "_invoke_stage", fail_without_call)
    with pytest.raises(_StagedGenerationFailure) as raised:
        service._generate_stage_with_auto_repair(
            run,
            None,
            "core_concept",
            prompt,
            lambda _turn: pytest.fail("validator should not run"),
        )

    assert raised.value.details["automatic_repair_status"] == "NOT_ATTEMPTED"
    assert raised.value.details["automatic_repair_reason"] == "LEGACY_RUN_NOT_AUTHORIZED"
    assert provider.requests == []


def test_live_provider_timeout_does_not_trigger_a_second_paid_call(tmp_path, monkeypatch) -> None:
    provider = FakeProvider([])
    service, _ = _service(tmp_path, provider)
    prepared = service._prepare_staged_generation({
        "character_id": CHARACTER_ID,
        "brief": BRIEF,
        "scope": ["all"],
    })
    with PersistenceUnitOfWork(tmp_path / "studio.sqlite3") as unit:
        unit.combat_skillkit_generation_runs.create(
            "provider-timeout-v4-run",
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
            "provider-timeout-v4-run",
            status="RUNNING",
            current_stage="core_concept",
        )
    run = service._load_generation_run("provider-timeout-v4-run")
    prompt = service._build_stage_a_prompt(run)
    failure = _StagedGenerationFailure(
        code="COMBAT_SKILLKIT_AI_FAILED",
        message="Provider timeout",
        stage="core_concept",
        reason_code="PROVIDER_TIMEOUT",
        details={
            "failure_category": "provider",
            "reason_code": "PROVIDER_TIMEOUT",
            "provider_call_status": "FAILED",
        },
        audit={
            "stage": "core_concept",
            "outcome": "FAILED",
            "provider_call_status": "FAILED",
        },
    )

    def fail_before_response(*_args, **_kwargs):
        raise failure

    monkeypatch.setattr(service, "_invoke_stage", fail_before_response)
    with pytest.raises(_StagedGenerationFailure) as raised:
        service._generate_stage_with_auto_repair(
            run,
            None,
            "core_concept",
            prompt,
            lambda _turn: pytest.fail("provider failure must not reach validation"),
        )

    assert raised.value.details["automatic_repair_status"] == "NOT_ATTEMPTED"
    assert raised.value.details["automatic_repair_reason"] == "PROVIDER_OR_INTERNAL_FAILURE_NOT_REPAIRABLE"
    assert provider.requests == []


def test_cancel_before_auto_repair_reservation_makes_no_second_provider_call(tmp_path, monkeypatch) -> None:
    concept = _concept_v2()
    invalid_mechanics = _mechanics_v2().model_dump(mode="python")
    invalid_mechanics["skills"]["support"]["actions"] = []
    invalid_mechanics["skills"]["support"]["modes"] = []
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(invalid_mechanics, ensure_ascii=False), "stop"),
        (json.dumps(_mechanics_v2().model_dump(mode="json"), ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    prompt_ready = threading.Event()
    release_prompt = threading.Event()
    original_builder = service._build_auto_repair_prompt

    def pause_before_reservation(*args, **kwargs):
        prompt_ready.set()
        assert release_prompt.wait(timeout=5)
        return original_builder(*args, **kwargs)

    monkeypatch.setattr(service, "_build_auto_repair_prompt", pause_before_reservation)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        accepted = _start(client)
        assert prompt_ready.wait(timeout=5)
        cancelled = client.post(
            f"/api/combat-designer/ai/generation-runs/{accepted['run_id']}/cancel"
        )
        assert cancelled.status_code == 200
        release_prompt.set()
        result = _poll(client, accepted["run_id"])

    assert result["status"] == "CANCELLED"
    assert result["stage_status"]["core_concept"] == "SUCCEEDED"
    assert result["core_proposal"] == concept.model_dump(mode="json")
    assert result["error"]["details"]["automatic_repair_status"] == "NOT_ATTEMPTED"
    assert result["error"]["details"]["automatic_repair_reason"] == "CANCELLED_BEFORE_REPAIR"
    assert not any(audit.get("attempt_kind") == "AI_REPAIR" for audit in result["audits"])
    assert len(provider.requests) == 2


def test_restart_marks_reserved_auto_repair_unknown_and_never_repeats_it(tmp_path) -> None:
    provider = FakeProvider([])
    service, _ = _service(tmp_path, provider)
    prepared = service._prepare_staged_generation({
        "character_id": CHARACTER_ID,
        "brief": BRIEF,
        "scope": ["all"],
    })
    concept = _concept_v2().model_dump(mode="json")
    audits = [
        {
            "stage": "skill_mechanics",
            "outcome": "FAILED",
            "attempt_id": "initial-attempt",
            "attempt_kind": "INITIAL_GENERATION",
            "attempt_index": 1,
            "attempt_state": "COMPLETED",
            "provider_call_status": "RESPONSE_RECEIVED",
            "usage": {"input_tokens": 10, "output_tokens": 5, "total_tokens": 15},
        },
        {
            "stage": "skill_mechanics",
            "outcome": "IN_PROGRESS",
            "attempt_id": "reserved-repair",
            "attempt_kind": "AI_REPAIR",
            "attempt_index": 2,
            "attempt_state": "STARTING",
            "provider_call_status": "UNKNOWN",
            "usage": None,
        },
    ]
    with PersistenceUnitOfWork(tmp_path / "studio.sqlite3") as unit:
        unit.combat_skillkit_generation_runs.create(
            "restart-v4-run",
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
        saved = unit.combat_skillkit_generation_runs.get("restart-v4-run")
        stage_status = dict(saved.stage_status)
        stage_status["core_concept"] = "SUCCEEDED"
        stage_status["skill_mechanics"] = "AI_REPAIRING"
        unit.combat_skillkit_generation_runs.update(
            "restart-v4-run",
            expected_revision=saved.revision,
            status="RUNNING",
            current_stage="skill_mechanics",
            stage_status=stage_status,
            core_proposal=concept,
            audits=audits,
        )

    assert service.recover_after_restart() == 1
    interrupted = service.get_ai_generation_run("restart-v4-run")
    assert interrupted["status"] == "INTERRUPTED_UNKNOWN"
    assert interrupted["stage_status"]["skill_mechanics"] == "INTERRUPTED_UNKNOWN"
    assert _provider_call_audits(interrupted)[1]["attempt_state"] == "INTERRUPTED_UNKNOWN"
    assert _provider_call_audits(interrupted)[1]["provider_call_status"] == "UNKNOWN"
    assert interrupted["resume_available"] is False
    with pytest.raises(WebApplicationError) as raised:
        service.resume_ai_generation_run("restart-v4-run")
    assert "模型调用上限" in raised.value.message
    assert provider.requests == []


def test_concurrent_repair_reservation_is_idempotent_and_counts_one_call(tmp_path) -> None:
    provider = FakeProvider([])
    service, _ = _service(tmp_path, provider)
    prepared = service._prepare_staged_generation({
        "character_id": CHARACTER_ID,
        "brief": BRIEF,
        "scope": ["all"],
    })
    with PersistenceUnitOfWork(tmp_path / "studio.sqlite3") as unit:
        unit.combat_skillkit_generation_runs.create(
            "concurrent-v4-run",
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
            "concurrent-v4-run",
            status="RUNNING",
            current_stage="core_concept",
        )
        revision_before_reservation = unit.combat_skillkit_generation_runs.get(
            "concurrent-v4-run"
        ).revision
    initial_audit = {
        "stage": "core_concept",
        "outcome": "FAILED",
        "provider": "deepseek",
        "model": "deepseek-flash",
        "response_contract": COMBAT_SKILLKIT_CONCEPT_IR_V2,
        "provider_call_status": "RESPONSE_RECEIVED",
        "usage": {"input_tokens": 12, "output_tokens": 3, "total_tokens": 15},
    }
    barrier = threading.Barrier(3)
    results: list[tuple[str | None, str]] = []

    def reserve() -> None:
        barrier.wait(timeout=5)
        results.append(service._reserve_auto_repair(
            "concurrent-v4-run",
            "core_concept",
            initial_audit,
            COMBAT_SKILLKIT_CONCEPT_IR_V2,
            repair_reason="STAGE_RESPONSE_SCHEMA_INVALID",
        ))

    workers = [threading.Thread(target=reserve) for _ in range(2)]
    for worker in workers:
        worker.start()
    barrier.wait(timeout=5)
    for worker in workers:
        worker.join(timeout=5)

    assert all(not worker.is_alive() for worker in workers)
    assert len(results) == 2
    assert sum(reason == "RESERVED" for _attempt_id, reason in results) == 1
    assert sum(reason == "REPAIR_ALREADY_RESERVED" for _attempt_id, reason in results) == 1
    run = service._load_generation_run("concurrent-v4-run")
    assert run.revision == revision_before_reservation + 1
    assert len(run.audits) == 2
    assert [item.get("attempt_kind") for item in run.audits] == [
        "INITIAL_GENERATION", "AI_REPAIR",
    ]
    assert [item.get("attempt_index") for item in run.audits] == [1, 2]
    assert run.audits[0]["usage"]["total_tokens"] == 15
    assert run.audits[1]["attempt_state"] == "STARTING"
    assert run.audits[1]["usage"] is None
    assert provider.requests == []


def test_parallel_repair_reservations_for_distinct_runs_both_succeed(tmp_path) -> None:
    provider = FakeProvider([])
    service, _ = _service(tmp_path, provider)
    prepared = service._prepare_staged_generation({
        "character_id": CHARACTER_ID,
        "brief": BRIEF,
        "scope": ["all"],
    })
    run_ids = ["parallel-repair-run-a", "parallel-repair-run-b"]
    with PersistenceUnitOfWork(tmp_path / "studio.sqlite3") as unit:
        for index, run_id in enumerate(run_ids):
            unit.combat_skillkit_generation_runs.create(
                run_id,
                character_id=f"{CHARACTER_ID}-parallel-{index}",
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
                run_id,
                status="RUNNING",
                current_stage="core_concept",
            )

    initial_audit = {
        "stage": "core_concept",
        "outcome": "FAILED",
        "provider": "deepseek",
        "model": "deepseek-flash",
        "response_contract": COMBAT_SKILLKIT_CONCEPT_IR_V2,
        "provider_call_status": "RESPONSE_RECEIVED",
        "usage": {"input_tokens": 12, "output_tokens": 3, "total_tokens": 15},
    }
    barrier = threading.Barrier(3)
    results: list[tuple[str, str | None, str]] = []

    def reserve(run_id: str) -> None:
        barrier.wait(timeout=5)
        attempt_id, reason = service._reserve_auto_repair(
            run_id,
            "core_concept",
            initial_audit,
            COMBAT_SKILLKIT_CONCEPT_IR_V2,
            repair_reason="STAGE_RESPONSE_SCHEMA_INVALID",
        )
        results.append((run_id, attempt_id, reason))

    workers = [threading.Thread(target=reserve, args=(run_id,)) for run_id in run_ids]
    for worker in workers:
        worker.start()
    barrier.wait(timeout=5)
    for worker in workers:
        worker.join(timeout=5)

    assert all(not worker.is_alive() for worker in workers)
    assert {(run_id, reason) for run_id, _attempt_id, reason in results} == {
        (run_id, "RESERVED") for run_id in run_ids
    }
    for run_id in run_ids:
        run = service._load_generation_run(run_id)
        assert len(run.audits) == 2
        assert [item.get("attempt_kind") for item in run.audits] == [
            "INITIAL_GENERATION", "AI_REPAIR",
        ]
    assert provider.requests == []


def test_repair_reservation_retries_sqlite_lock_but_not_cas_conflict(tmp_path, monkeypatch) -> None:
    import web.services.combat_designer as combat_designer_module

    provider = FakeProvider([])
    service, _ = _service(tmp_path, provider)
    prepared = service._prepare_staged_generation({
        "character_id": CHARACTER_ID,
        "brief": BRIEF,
        "scope": ["all"],
    })
    run_id = "repair-reservation-lock-retry"
    with PersistenceUnitOfWork(tmp_path / "studio.sqlite3") as unit:
        unit.combat_skillkit_generation_runs.create(
            run_id,
            character_id=f"{CHARACTER_ID}-lock-retry",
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
            run_id,
            status="RUNNING",
            current_stage="core_concept",
        )
    initial_audit = {
        "stage": "core_concept",
        "outcome": "FAILED",
        "provider": "deepseek",
        "model": "deepseek-flash",
        "response_contract": COMBAT_SKILLKIT_CONCEPT_IR_V2,
        "provider_call_status": "RESPONSE_RECEIVED",
        "usage": {"input_tokens": 12, "output_tokens": 3, "total_tokens": 15},
    }

    original_uow = combat_designer_module.PersistenceUnitOfWork
    lock_failures_remaining = 1

    def fail_once_then_open(database_path, **kwargs):
        nonlocal lock_failures_remaining
        if lock_failures_remaining:
            lock_failures_remaining -= 1
            raise sqlite3.OperationalError("database is locked")
        return original_uow(database_path, **kwargs)

    monkeypatch.setattr(combat_designer_module, "PersistenceUnitOfWork", fail_once_then_open)
    attempt_id, reason = service._reserve_auto_repair(
        run_id,
        "core_concept",
        initial_audit,
        COMBAT_SKILLKIT_CONCEPT_IR_V2,
        repair_reason="STAGE_RESPONSE_SCHEMA_INVALID",
    )
    assert attempt_id is not None and reason == "RESERVED"
    run = service._load_generation_run(run_id)
    assert len(run.audits) == 2
    assert sum(item.get("attempt_kind") == "AI_REPAIR" for item in run.audits) == 1

    monkeypatch.setattr(combat_designer_module, "PersistenceUnitOfWork", original_uow)
    run_id = "repair-reservation-cas-conflict"
    with PersistenceUnitOfWork(tmp_path / "studio.sqlite3") as unit:
        unit.combat_skillkit_generation_runs.create(
            run_id,
            character_id=f"{CHARACTER_ID}-cas",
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
            run_id,
            status="RUNNING",
            current_stage="core_concept",
        )

    original_update = combat_designer_module.PersistenceUnitOfWork

    def always_conflict(database_path, **kwargs):
        unit = original_update(database_path, **kwargs)

        def conflict_update(*_args, **_kwargs):
            raise PersistenceWriteConflictError("stale run revision")

        unit.combat_skillkit_generation_runs.update = conflict_update
        return unit

    monkeypatch.setattr(combat_designer_module, "PersistenceUnitOfWork", always_conflict)
    attempt_id, reason = service._reserve_auto_repair(
        run_id,
        "core_concept",
        initial_audit,
        COMBAT_SKILLKIT_CONCEPT_IR_V2,
        repair_reason="STAGE_RESPONSE_SCHEMA_INVALID",
    )
    assert attempt_id is None
    assert reason == "RUN_REVISION_CAS_CONFLICT"
    monkeypatch.setattr(combat_designer_module, "PersistenceUnitOfWork", original_update)
    assert service._load_generation_run(run_id).audits == []
    assert provider.requests == []


def test_repair_reservation_fails_closed_after_bounded_real_sqlite_lock_wait(tmp_path) -> None:
    provider = FakeProvider([])
    service, _ = _service(tmp_path, provider)
    prepared = service._prepare_staged_generation({
        "character_id": CHARACTER_ID,
        "brief": BRIEF,
        "scope": ["all"],
    })
    database_path = tmp_path / "studio.sqlite3"
    run_id = "repair-reservation-held-sqlite-lock"
    with PersistenceUnitOfWork(database_path) as unit:
        record = unit.combat_skillkit_generation_runs.create(
            run_id,
            character_id=f"{CHARACTER_ID}-held-lock",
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
            run_id,
            expected_revision=record.revision,
            status="RUNNING",
            current_stage="core_concept",
        )
    initial_audit = {
        "stage": "core_concept",
        "outcome": "FAILED",
        "provider": "deepseek",
        "model": "deepseek-flash",
        "response_contract": COMBAT_SKILLKIT_CONCEPT_IR_V2,
        "provider_call_status": "RESPONSE_RECEIVED",
        "usage": {"input_tokens": 12, "output_tokens": 3, "total_tokens": 15},
    }

    lock_holder = sqlite3.connect(database_path, isolation_level=None, timeout=0)
    try:
        lock_holder.execute("BEGIN IMMEDIATE")
        started_at = time.monotonic()
        attempt_id, reason = service._reserve_auto_repair(
            run_id,
            "core_concept",
            initial_audit,
            COMBAT_SKILLKIT_CONCEPT_IR_V2,
            repair_reason="STAGE_RESPONSE_SCHEMA_INVALID",
        )
        elapsed = time.monotonic() - started_at
    finally:
        lock_holder.rollback()
        lock_holder.close()

    saved = service._load_generation_run(run_id)
    assert attempt_id is None
    assert reason == "SQLITE_LOCK_RETRY_EXHAUSTED"
    assert elapsed < 3.0
    assert saved.revision == record.revision + 1
    assert saved.audits == []
    assert provider.requests == []


def test_repair_reservation_barrier_pressure_keeps_one_reservation_per_run(tmp_path) -> None:
    provider = FakeProvider([])
    service, _ = _service(tmp_path, provider)
    prepared = service._prepare_staged_generation({
        "character_id": CHARACTER_ID,
        "brief": BRIEF,
        "scope": ["all"],
    })
    database_path = tmp_path / "studio.sqlite3"
    initial_audit = {
        "stage": "core_concept",
        "outcome": "FAILED",
        "provider": "deepseek",
        "model": "deepseek-flash",
        "response_contract": COMBAT_SKILLKIT_CONCEPT_IR_V2,
        "provider_call_status": "RESPONSE_RECEIVED",
        "usage": {"input_tokens": 12, "output_tokens": 3, "total_tokens": 15},
    }

    for iteration in range(20):
        run_id = f"repair-reservation-pressure-{iteration}"
        with PersistenceUnitOfWork(database_path) as unit:
            record = unit.combat_skillkit_generation_runs.create(
                run_id,
                character_id=f"{CHARACTER_ID}-pressure-{iteration}",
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
                run_id,
                expected_revision=record.revision,
                status="RUNNING",
                current_stage="core_concept",
            )

        barrier = threading.Barrier(3)
        results: list[tuple[str | None, str]] = []

        def reserve() -> None:
            barrier.wait(timeout=5)
            results.append(service._reserve_auto_repair(
                run_id,
                "core_concept",
                initial_audit,
                COMBAT_SKILLKIT_CONCEPT_IR_V2,
                repair_reason="STAGE_RESPONSE_SCHEMA_INVALID",
            ))

        workers = [threading.Thread(target=reserve) for _ in range(2)]
        for worker in workers:
            worker.start()
        barrier.wait(timeout=5)
        for worker in workers:
            worker.join(timeout=5)

        assert all(not worker.is_alive() for worker in workers)
        assert sum(reason == "RESERVED" for _attempt_id, reason in results) == 1
        assert sum(reason == "REPAIR_ALREADY_RESERVED" for _attempt_id, reason in results) == 1
        saved = service._load_generation_run(run_id)
        assert len(saved.audits) == 2
        assert sum(item.get("attempt_kind") == "AI_REPAIR" for item in saved.audits) == 1

    assert provider.requests == []


def test_core_concept_truncation_is_repaired_once_without_restarting_later_stages(tmp_path) -> None:
    responses = [
        ('{"schema_version":"combat_skillkit_concept_ir_v1",', "length"),
        *_three_stage_responses(),
    ]
    provider = FakeProvider(responses)
    service, _ = _service(tmp_path, provider)
    with TestClient(
        create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service),
        client=("127.0.0.1", 8000),
    ) as client:
        accepted = _start(client)
        completed = _poll(client, accepted["run_id"])

    assert completed["status"] == "SUCCEEDED"
    assert completed["core_proposal"] == _concept_v2().model_dump(mode="json")
    call_audits = _provider_call_audits(completed)
    assert call_audits[0]["finish_reason"] == "length"
    assert call_audits[1]["attempt_kind"] == "AI_REPAIR"
    assert call_audits[1]["automatic_repair_status"] == "SUCCEEDED"
    assert len(provider.requests) == 5
    assert [audit["stage"] for audit in call_audits] == [
        "core_concept", "core_concept", "skill_mechanics",
        "initial_numeric_design", "numeric_constellations",
    ]
    assert "玩家可见效果文本" in provider.requests[1]["messages"][0]["content"]


def test_numeric_stage_missing_target_is_corrected_without_repeating_a_or_b(tmp_path) -> None:
    concept = _concept_v2()
    mechanics = _mechanics_v2()
    numeric = _numeric(concept, mechanics).model_dump(mode="python")
    missing_key = next(iter(numeric["values"]))
    numeric["values"].pop(missing_key)
    valid_numeric = _numeric(concept, mechanics)
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(mechanics.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(numeric, ensure_ascii=False, default=float), "stop"),
        (json.dumps(valid_numeric.model_dump(mode="python"), ensure_ascii=False, default=float), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    app = create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)
    with TestClient(app, client=("127.0.0.1", 8000)) as client:
        accepted = _start(client)
        completed = _poll(client, accepted["run_id"])

    assert completed["status"] == "SUCCEEDED"
    assert completed["core_proposal"] is not None
    assert completed["skill_proposal"] is not None
    assert set(completed["numeric_proposal"]["values"]) == set(valid_numeric.values)
    assert {
        key: Decimal(value)
        for key, value in completed["numeric_proposal"]["values"].items()
    } == {
        key: Decimal(value)
        for key, value in valid_numeric.values.items()
    }
    numeric_attempts = [
        audit for audit in completed["audits"]
        if audit["stage"] == "numeric_constellations"
    ]
    assert numeric_attempts[0]["outcome"] == "FAILED"
    assert numeric_attempts[1]["attempt_kind"] == "AI_REPAIR"
    assert numeric_attempts[1]["automatic_repair_status"] == "SUCCEEDED"
    assert [audit["stage"] for audit in _provider_call_audits(completed)] == [
        "core_concept", "skill_mechanics", "initial_numeric_design",
        "numeric_constellations", "numeric_constellations",
    ]
    assert len(provider.requests) == 5
    repair_request = json.dumps(provider.requests[4], ensure_ascii=False)
    assert "含糊描述" in provider.requests[4]["messages"][0]["content"]
    assert f"values.{missing_key}" in repair_request


def test_numeric_auto_repair_failure_keeps_stage_history_and_does_not_replay_provider(tmp_path) -> None:
    concept = _concept_v2()
    mechanics = _mechanics_v2()
    invalid_numeric = _numeric(concept, mechanics).model_dump(mode="python")
    invalid_numeric["values"].pop(next(iter(invalid_numeric["values"])))
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(mechanics.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(invalid_numeric, ensure_ascii=False, default=float), "stop"),
        (json.dumps(invalid_numeric, ensure_ascii=False, default=float), "stop"),
    ])
    service, _ = _service(tmp_path, provider)

    with TestClient(
        create_app(
            database_path=tmp_path / "studio.sqlite3",
            combat_designer_service=service,
        ),
        client=("127.0.0.1", 8000),
    ) as client:
        accepted = _start(client)
        failed = _poll(client, accepted["run_id"])
        with PersistenceUnitOfWork(tmp_path / "studio.sqlite3") as unit:
            saved = unit.combat_skillkit_generation_runs.get(accepted["run_id"])
            error = dict(saved.error)
            details = dict(error["details"])
            artifact_id = details.pop("diagnostic_artifact_id")
            details.pop("diagnostic_artifact_expires_at", None)
            details["diagnostic_artifact_status"] = "NOT_SAVED"
            error["details"] = details
            unit.combat_skillkit_generation_runs.update(
                saved.run_id,
                expected_revision=saved.revision,
                error=error,
            )
        service.response_artifact_store.delete(artifact_id)
        replay = client.post(
            f"/api/combat-designer/ai/generation-runs/{accepted['run_id']}/replay-stage-c"
        )

    assert failed["status"] == "FAILED"
    assert failed["stage_status"]["core_concept"] == "SUCCEEDED"
    assert failed["stage_status"]["skill_mechanics"] == "SUCCEEDED"
    assert failed["stage_status"]["initial_numeric_design"] == "SUCCEEDED"
    assert failed["error"]["details"]["diagnostic_artifact_status"] == "AVAILABLE"
    assert failed["error"]["details"]["automatic_repair_status"] == "FAILED"
    assert replay.status_code == 409
    assert replay.json()["error"]["details"]["diagnostic_artifact_status"] == "NOT_SAVED"
    assert len(provider.requests) == 5


def test_numeric_stage_reports_growth_anchor_expected_and_actual_type_without_values(tmp_path) -> None:
    concept = _concept_v2()
    mechanics = _mechanics_v2()
    payload = _numeric(concept, mechanics).model_dump(mode="python")
    damaged_target = next(key for key in payload["values"] if key.startswith("damage_q_"))
    payload["growth_curve_overrides"] = [{
        "curve_id": "q_custom_curve",
        "target_ids": [damaged_target],
        "anchors": [
            {"level": 6, "factor": "not-a-number-private-value"},
            {"level": 12, "factor": "2.0"},
            {"level": 15, "factor": "2.5"},
        ],
    }]
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(mechanics.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(payload, ensure_ascii=False, default=float), "stop"),
        (json.dumps(payload, ensure_ascii=False, default=float), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        accepted = _start(client)
        failed = _poll(client, accepted["run_id"])

    assert failed["status"] == "FAILED"
    assert failed["stage_status"]["core_concept"] == "SUCCEEDED"
    assert failed["stage_status"]["skill_mechanics"] == "SUCCEEDED"
    error = failed["error"]["details"]["field_errors"][0]
    assert "level_values" in error["field_path"]
    assert error["rule_code"] == "FIELD_TYPE_NUMBER"
    assert error["expected_type"] in {"数值", "有限数值"}
    assert error["actual_type"] == "string"
    assert error["repairability"] == "NOT_ASSESSED"
    assert failed["error"]["details"]["automatic_repair_status"] == "FAILED"
    assert "not-a-number-private-value" not in json.dumps(failed["error"], ensure_ascii=False)
    assert len(provider.requests) == 5


def test_legacy_growth_anchor_value_errors_have_safe_rule_mapping() -> None:
    concept = _concept_v2()
    mechanics = _mechanics_v2()
    values = _numeric(concept, mechanics).values
    constellations = [item.model_dump(mode="python") for item in _numeric(concept, mechanics).constellations]
    invalid_anchors = [
        (
            {"level_1": "1.1", "level_6": "1.4", "level_12": "2", "level_15": "2.5"},
            "GROWTH_ANCHOR_LEVEL_1_INVALID",
        ),
        (
            {"level_1": "1", "level_6": "0", "level_12": "2", "level_15": "2.5"},
            "GROWTH_ANCHOR_VALUE_INVALID",
        ),
    ]

    for anchors, expected_rule in invalid_anchors:
        payload = {
            "schema_version": "combat_skillkit_numeric_ir_v1",
            "values": values,
            "growth_anchors": anchors,
            "constellations": constellations,
        }
        try:
            CombatSkillKitNumericIRV1.model_validate(payload)
        except ValidationError as error:
            details = _safe_validation_field_errors(error, payload)
        else:
            raise AssertionError("legacy invalid growth anchors must remain rejected")
        assert details[0]["field_path"] == "growth_anchors"
        assert details[0]["error_type"] == "value_error"
        assert details[0]["rule_code"] == expected_rule
        assert details[0]["actual_type"] == "object"
        assert json.dumps(details, ensure_ascii=False).find("1.1") == -1


def test_diagnostic_artifact_replay_and_delete_routes_reject_non_loopback_clients(tmp_path) -> None:
    provider = FakeProvider([])
    service, _ = _service(tmp_path, provider)
    app = create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)

    with TestClient(app, client=("192.0.2.10", 8000)) as client:
        replay = client.post("/api/combat-designer/ai/generation-runs/unknown/replay-stage-c")
        delete = client.delete("/api/combat-designer/ai/generation-runs/unknown/diagnostic-artifact")

    assert replay.status_code == 403
    assert delete.status_code == 403
    assert provider.requests == []


def test_mechanism_validation_failure_resumes_without_model_call(tmp_path) -> None:
    provider = FakeProvider(_three_stage_responses())
    service, _ = _service(tmp_path, provider)
    evaluations = iter([
        {
            "findings": [{"blocking": True, "field_path": "skills.q", "code": "SYNTHETIC_BLOCK"}],
            "canon": {"status": "NOT_RUN"},
            "kit": {},
        },
        {"findings": [], "canon": {"status": "NOT_RUN"}},
    ])
    service.evaluate = lambda _kit: next(evaluations)

    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        accepted = _start(client)
        failed = _poll(client, accepted["run_id"])

        assert failed["status"] == "FAILED"
        assert failed["current_stage"] == "mechanism_validation"
        assert failed["stage_status"]["compile"] == "SUCCEEDED"
        assert failed["stage_status"]["mechanism_validation"] == "FAILED"
        assert failed["error"]["code"] == "COMBAT_SKILLKIT_MECHANISM_VALIDATION_FAILED"
        assert not any(audit.get("attempt_kind") == "AI_REPAIR" for audit in failed["audits"])

        resumed = client.post(
            f"/api/combat-designer/ai/generation-runs/{accepted['run_id']}/resume"
        )
        assert resumed.status_code == 202
        completed = _poll(client, accepted["run_id"])

    assert completed["status"] == "SUCCEEDED"
    assert completed["stage_status"]["mechanism_validation"] == "NOT_RUN"
    assert completed["stage_status"]["human_review"] == "REVIEW_REQUIRED"
    assert completed["current_stage"] == "human_review"
    assert len(provider.requests) == 4


def test_cancel_after_core_response_keeps_stage_a_and_skips_stage_b(tmp_path) -> None:
    started = threading.Event()
    release = threading.Event()
    responses = _three_stage_responses()
    provider = FakeProvider(
        responses,
        started=started,
        release=release,
    )
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        accepted = _start(client)
        assert started.wait(timeout=5)
        cancelled = client.post(
            f"/api/combat-designer/ai/generation-runs/{accepted['run_id']}/cancel"
        )
        assert cancelled.status_code == 200
        release.set()
        result = _poll(client, accepted["run_id"])
        assert result["status"] == "CANCELLED"
        assert result["core_proposal"] is not None
        assert result["stage_status"]["skill_mechanics"] == "CANCELLED"
        assert len(provider.requests) == 1
        resumed = client.post(f"/api/combat-designer/ai/generation-runs/{accepted['run_id']}/resume")
        assert resumed.status_code == 202, resumed.text
        completed = _poll(client, accepted["run_id"])

    assert result["status"] == "CANCELLED"
    assert completed["status"] == "SUCCEEDED"
    assert completed["resume_count"] == 1
    assert completed["core_proposal"] == result["core_proposal"]
    assert sum(audit.get("stage") == "core_concept" for audit in completed["audits"]) == 1
    assert len(provider.requests) == 4


def test_stage_b_omits_repeated_summary_but_keeps_shared_brief_and_profile_facts(tmp_path) -> None:
    # Keep the sentinel below the existing 3 KB per-section context cap; this
    # test checks Stage A/B routing, not the separate long-text compaction rule.
    marker = "WORLD_CONTEXT_MARKER_ONLY_FOR_STAGE_A: 角色战斗定位与武器动作已确认。"
    weapon_marker = "WEAPON_FACT_REQUIRED_FOR_STAGE_B: 纸质风筝骨架可折叠为护臂。"
    combat_marker = "COMBAT_FACT_REQUIRED_FOR_STAGE_B: 角色负责近距离控制和队伍保护。"
    provider = FakeProvider(_three_stage_responses())
    class ContextAdapter(LocalCombatWorldAdapter):
        def get_character(self, character_id: str):
            character = super().get_character(character_id)
            character.context["summary"] = marker
            character.context["weapon_design"] = weapon_marker
            character.context["combat_context"] = combat_marker
            return character

        def standard_skill_growth_curve(self, _character_id=None):
            return {
                "curve_id": CANON_STANDARD_GROWTH_CURVE_ID,
                "factors": [str(Decimal("1") + Decimal(index) / Decimal("10")) for index in range(15)],
            }

    service, _ = _service(tmp_path, provider, adapter=ContextAdapter())

    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        accepted = _start(client)
        _poll(client, accepted["run_id"])

    requests_json = [json.dumps(request["messages"], ensure_ascii=False) for request in provider.requests]
    assert marker in requests_json[0]
    assert marker not in requests_json[1]
    assert weapon_marker in requests_json[0] and weapon_marker in requests_json[1]
    assert combat_marker in requests_json[0] and combat_marker in requests_json[1]

    stage_a_payload = json.loads(provider.requests[0]["messages"][1]["content"])
    stage_b_payload = json.loads(provider.requests[1]["messages"][1]["content"])
    stage_a_requirement = stage_a_payload["character_creative_context"]["sources"]["user_requirement"]
    stage_b_context = stage_b_payload["character_creative_context"]
    stage_b_requirement = stage_b_context["sources"]["user_requirement"]
    assert stage_a_payload["brief"] == BRIEF
    assert stage_a_requirement["content"] == stage_b_requirement["content"] == BRIEF
    assert stage_a_requirement["content_fingerprint"] == stage_b_requirement["content_fingerprint"]
    profile = stage_b_context["sources"]["character_profile"]
    assert "summary" not in profile["facts"]
    assert profile["omission_reasons"]["summary"] == "already_received_and_distilled_by_stage_a"
    assert profile["facts"]["weapon_design"] == weapon_marker
    assert profile["facts"]["combat_context"] == combat_marker
    assert BRIEF in requests_json[2]
    assert len(provider.requests) == 4


def test_complex_skill_stage_stays_under_contract_cap_and_completes(tmp_path) -> None:
    concept = _concept_v2()
    mechanics = _pad_mechanics(_mechanics_v2(), add_actions=7)
    numeric = _numeric(concept, mechanics)
    serialized = json.dumps(mechanics.model_dump(mode="json"), ensure_ascii=False, separators=(",", ":"))
    response_characters = len(serialized)
    action_count = sum(
        len(skill.actions) + sum(len(mode.actions) for mode in skill.modes)
        for skill in mechanics.skills.values()
    )
    assert action_count == 18
    assert response_characters < COMPACT_OUTPUT_CHARACTER_BUDGETS["skill_mechanics"]
    assert response_characters < COMPACT_OUTPUT_TOKEN_BUDGETS["skill_mechanics"]

    provider = FakeProvider(_three_stage_responses(concept, mechanics, numeric))
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        accepted = _start(client)
        completed = _poll(client, accepted["run_id"])

    assert completed["status"] == "SUCCEEDED"
    assert completed["stage_status"]["skill_mechanics"] == "SUCCEEDED"
    assert _provider_call_audits(completed)[1]["output_token_budget"] == 8192
    assert len(provider.requests) == 4


def test_oversized_invalid_envelope_is_rejected_without_overwriting_completed_concept(tmp_path) -> None:
    concept = _concept_v2()
    oversized_mechanics = _mechanics_v2().model_dump(mode="json")
    oversized_mechanics["diagnostic_padding"] = "x" * 15000
    response_characters = len(json.dumps(
        oversized_mechanics,
        ensure_ascii=False,
        separators=(",", ":"),
    ))
    assert response_characters > COMPACT_OUTPUT_CHARACTER_BUDGETS["skill_mechanics"]
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(oversized_mechanics, ensure_ascii=False), "stop"),
        (json.dumps(oversized_mechanics, ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        accepted = _start(client)
        failed = _poll(client, accepted["run_id"])

    assert failed["status"] == "FAILED"
    assert failed["current_stage"] == "skill_mechanics"
    assert failed["core_proposal"] == concept.model_dump(mode="json")
    assert failed["skill_proposal"] is None
    assert failed["error"]["code"] == "COMBAT_SKILLKIT_STAGE_RESPONSE_TOO_LARGE"
    assert failed["error"]["details"]["provider_call_status"] == "RESPONSE_RECEIVED"
    details = failed["error"]["details"]
    assert details["response_character_count"] == response_characters
    assert details["maximum_response_characters"] == COMPACT_OUTPUT_CHARACTER_BUDGETS["skill_mechanics"]
    assert details["automatic_repair_status"] == "NOT_ATTEMPTED"
    assert details["automatic_repair_reason"] == "REPAIR_SCOPE_UNVERIFIABLE"
    assert details["diagnostic_artifact_status"] == "AVAILABLE"
    assert all(item["attempt_kind"] != "AI_REPAIR" for item in _provider_call_audits(failed))
    assert len(provider.requests) == failed["provider_transport_budget"]["used"] == 2


def test_unapplied_guided_skill_proposal_requires_new_consent_and_is_persisted_on_accept(tmp_path) -> None:
    provider = FakeProvider(_three_stage_responses())
    service, _ = _service(tmp_path, provider)
    support_mechanics = _mechanics_v2().model_dump(mode="json")["skills"]["support"]
    support_mechanics["description"] = "切换后触发一次协同打击。"
    skill_response = {
        "schema_version": "combat_authoring_skill_ir_v1",
        "slot": "support",
        "skill": support_mechanics,
    }

    with TestClient(create_app(database_path=tmp_path / "studio.sqlite3", combat_designer_service=service)) as client:
        accepted_run = _start(client)
        completed_run = _poll(client, accepted_run["run_id"])
        run_id = accepted_run["run_id"]
        draft_url = f"/api/combat-designer/ai/generation-runs/{run_id}/authoring-draft"

        authoring = client.get(draft_url).json()
        # Set up a historical partial-draft fixture directly. Ordinary text
        # saves must not erase an already confirmed Typed mechanic source.
        with PersistenceUnitOfWork(service.database_path) as unit:
            stored = unit.combat_skillkit_drafts.get(authoring["draft_id"])
            partial = copy.deepcopy(stored.payload)
            partial["skills"].pop("support")
            unit.combat_skillkit_drafts.update(
                stored.draft_id,
                stored.revision,
                payload=partial,
                source_fingerprint=stored.source_fingerprint,
            )
            unit.commit()
        authoring = client.get(draft_url).json()
        assert "support" in authoring["missing_slots"]
        assert authoring["completion_plan"] == {
            "missing_core_concept": False,
            "missing_skill_slots": ["support"],
            "needs_constellations": True,
            "needs_numeric_values": True,
            "needs_numeric": True,
        }

        provider.responses.append((json.dumps(skill_response, ensure_ascii=False), "stop"))
        proposal_url = f"{draft_url}/propose-skill"
        proposal_payload = {
            "slot": "support",
            "instruction": "补全缺失的支援技能。",
            "expected_revision": authoring["revision"],
        }
        proposal_response = client.post(proposal_url, json=proposal_payload)
        assert proposal_response.status_code == 200, proposal_response.text
        proposal = proposal_response.json()
        assert proposal["skill"]["name"]
        assert len(provider.requests) == 5

        repeated = client.post(proposal_url, json=proposal_payload)
        assert repeated.status_code == 409
        assert repeated.json()["error"]["code"] == "COMBAT_AUTHORING_UNAPPLIED_PROPOSAL_REQUIRES_CONSENT"
        assert len(provider.requests) == 5

        completed_draft = copy.deepcopy(authoring["draft"])
        completed_draft["skills"]["support"] = proposal["skill"]
        saved_complete = client.put(draft_url, json={
            "expected_revision": proposal["expected_revision"],
            "base_draft": authoring["draft"],
            "draft": completed_draft,
        })
        assert saved_complete.status_code == 200, saved_complete.text

        refreshed_run = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()
        saved_attempt = next(
            audit for audit in refreshed_run["audits"]
            if audit.get("stage") == "authoring_skill" and audit.get("target_slot") == "support"
        )
        assert saved_attempt["proposal_applied"] is True
        assert saved_attempt["applied_draft_revision"] == saved_complete.json()["revision"]
        assert completed_run["status"] == "SUCCEEDED"


def _generation_failure_summary_run(
    *,
    status: str = "FAILED",
    stage: str = "skill_mechanics",
    error: dict | None = None,
    audits: list[dict] | None = None,
    with_core: bool = True,
) -> SimpleNamespace:
    return SimpleNamespace(
        run_id="failure-summary-test-run",
        character_id=CHARACTER_ID,
        provider="deepseek_official",
        model="deepseek-flash",
        pipeline_version=6,
        scope=["all", "product_workbench_vnext"],
        status=status,
        current_stage=stage,
        stage_status={
            "core_concept": "SUCCEEDED" if with_core else "NOT_STARTED",
            "skill_mechanics": "FAILED" if status == "FAILED" and stage == "skill_mechanics" else "NOT_STARTED",
            "initial_numeric_design": "NOT_STARTED",
            "numeric_constellations": "FAILED" if status == "FAILED" and stage == "numeric_constellations" else "NOT_STARTED",
            "compile": "NOT_STARTED",
            "mechanism_validation": "NOT_STARTED",
            "human_review": "NOT_STARTED",
        },
        error=error,
        audits=audits or [],
        core_proposal={"schema_version": "combat_skillkit_concept_ir_v2"} if with_core else None,
        skill_proposal=None,
        numeric_proposal=None,
        final_kit=None,
        character_context={
            "_combat_designer_current_authoring_draft": {
                "draft_id": "combat-kit-test-draft",
                "revision": 26,
            }
        },
        created_at="2026-11-17T01:21:01+00:00",
        updated_at="2026-11-17T01:21:17+00:00",
        revision=14,
    )


def test_generation_failure_summary_explains_stage_b_repair_and_draft_impact() -> None:
    error = {
        "code": "COMBAT_SKILLKIT_SKILL_IR_INVALID",
        "stage": "skill_mechanics",
        "reason_code": "STAGE_RESPONSE_SCHEMA_INVALID",
        "message": "This private message must not be used as a browser summary.",
        "details": {
            "failure_category": "schema_validation",
            "response_contract": COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
            "automatic_repair_status": "FAILED",
            "automatic_repair_attempts": 1,
            "diagnostic_artifact_status": "AVAILABLE",
            "field_errors": [
                {
                    "field_path": "skills.basic_attack.actions[1].resource_gain.kind_note_ignored",
                    "error_type": "extra_forbidden",
                    "rule_code": "FIELD_NOT_ALLOWED",
                    "message": "响应包含当前契约不允许的字段。",
                },
                {
                    "field_path": "skills.passive.actions[0].state_apply.kind_placeholder",
                    "error_type": "extra_forbidden",
                    "rule_code": "FIELD_NOT_ALLOWED",
                    "message": "响应包含当前契约不允许的字段。",
                },
                {
                    "field_path": "skills.support",
                    "error_type": "value_error",
                    "rule_code": "FREE_ACTIVATION_CONFLICT",
                    "message": "技能声明为无消耗，但同时包含冷却、充能或激活时资源消耗。",
                },
            ],
            "repair_field_errors": [
                {
                    "field_path": "skills.e.modes[0].actions[1].timing_intent",
                    "error_type": "stage_b_slot_validation_error",
                    "rule_code": "ACTION_EVENT_UNSUPPORTED",
                    "message": "动作类型、技能槽、模式与 machine_event 的组合没有对应消费者。",
                },
                {
                    "field_path": "skills.e.modes[0].actions[1].condition_state.id",
                    "error_type": "stage_b_slot_validation_error",
                    "rule_code": "STATE_CONSUMPTION_PRECONDITION_REQUIRED",
                    "message": "状态消费伤害缺少有效的前置状态引用。",
                },
            ],
            "raw_response": "UNSAFE_RESPONSE_BODY_MUST_NEVER_BE_COPIED",
        },
    }
    audits = [
        {
            "stage": "skill_mechanics",
            "outcome": "FAILED",
            "attempt_id": "initial-attempt",
            "attempt_kind": "INITIAL_GENERATION",
            "provider": "deepseek_official",
            "model": "deepseek-flash",
            "provider_call_status": "RESPONSE_RECEIVED",
            "attempt_count": 1,
            "retry_count": 0,
            "usage": {"input_tokens": 22384, "output_tokens": 1906, "total_tokens": 24290},
        },
        {
            "stage": "skill_mechanics",
            "outcome": "FAILED",
            "attempt_id": "repair-attempt",
            "attempt_kind": "AI_REPAIR",
            "provider": "deepseek_official",
            "model": "deepseek-flash",
            "provider_call_status": "RESPONSE_RECEIVED",
            "attempt_count": 1,
            "retry_count": 0,
            "usage": {"input_tokens": 28333, "output_tokens": 1897, "total_tokens": 30230},
        },
    ]
    run = _generation_failure_summary_run(error=error, audits=audits)

    summary = combat_designer_module._generation_failure_summary(
        run,
        effective_status="FAILED",
        status_evidence={"source": "DATABASE", "confidence": "AUTHORITATIVE"},
        resume_available=True,
    )

    assert summary["status"] == "FAILED"
    assert summary["category"] == "MECHANISM_CONTRACT_INVALID"
    assert summary["stage_label"] == "完整技能机制生成（Stage B）"
    assert "Support" in summary["reason"]
    assert "免费释放" in summary["reason"]
    assert "FREE" not in summary["reason"]
    assert summary["repair"]["status"] == "FAILED"
    assert summary["repair"]["attempts"] == 1
    assert len(summary["affected_fields"]) == 3
    assert len(summary["repair"]["remaining_issues"]) == 2
    assert summary["impact"]["candidate_status"] == "CORE_CONCEPT_ONLY"
    assert summary["impact"]["draft_write_status"] == "NOT_WRITTEN"
    assert summary["impact"]["draft_id"] == "combat-kit-test-draft"
    assert summary["impact"]["draft_revision"] == 26
    assert summary["provider_usage"]["calls"] == 2
    assert summary["provider_usage"]["transport_retries"] == 0
    assert summary["provider_usage"]["total_tokens"] == 54520
    assert summary["next_action"]["kind"] == "EXPLICIT_RESUME"
    assert summary["next_action"]["provider_call_may_occur"] is True
    assert "UNSAFE_RESPONSE_BODY_MUST_NEVER_BE_COPIED" not in summary["copy_text"]
    assert "This private message must not be used" not in summary["copy_text"]
    assert "kind_note_ignored" not in " ".join(item["label"] for item in summary["affected_fields"])
    assert "skills.basic_attack.actions[1].resource_gain.kind_note_ignored" in {
        item["field_path"] for item in summary["diagnostics"]["field_errors"]
    }


def test_generation_failure_summary_explains_resource_state_collision_and_repair_scope() -> None:
    error = {
        "code": "COMBAT_SKILLKIT_SKILL_IR_INVALID",
        "stage": "skill_mechanics",
        "reason_code": "STAGE_RESPONSE_SCHEMA_INVALID",
        "message": "private detail not shown to users",
        "details": {
            "failure_category": "schema_validation",
            "response_contract": COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
            "automatic_repair_status": "FAILED",
            "diagnostic_artifact_status": "AVAILABLE",
            "field_errors": [
                {
                    "field_path": "states[0].state.id",
                    "error_type": "stage_b_slot_validation_error",
                    "rule_code": "MECHANIC_ID_NAMESPACE_COLLISION",
                },
            ],
            "repair_field_errors": [
                {
                    "field_path": "skills.passive.reactive_damage[0].state.id",
                    "error_type": "stage_b_slot_validation_error",
                    "rule_code": "STATE_CREATION_PATH_REQUIRED",
                },
                {
                    "field_path": "mechanism_notes",
                    "error_type": "repair_scope_violation",
                    "rule_code": "VALID_CONTENT_CHANGED",
                },
            ],
        },
    }

    summary = combat_designer_module._generation_failure_summary(
        _generation_failure_summary_run(error=error),
        effective_status="FAILED",
        status_evidence={"source": "DATABASE", "confidence": "AUTHORITATIVE"},
        resume_available=True,
    )

    assert "State ID 与 Stage A Resource ID" in summary["affected_fields"][0]["reason"]
    repair_reasons = {item["field_path"]: item["reason"] for item in summary["repair"]["remaining_issues"]}
    assert "结构化创建来源" in repair_reasons["skills.passive.reactive_damage[0].state.id"]
    assert "未授权字段" in repair_reasons["mechanism_notes"]


@pytest.mark.parametrize(
    ("status", "stage", "error", "effective_status", "evidence", "expected_category", "resume_available"),
    [
        (
            "FAILED", "core_concept",
            {"code": "COMBAT_SKILLKIT_AI_FAILED", "stage": "core_concept", "reason_code": "PROVIDER_TIMEOUT", "details": {"failure_category": "provider"}},
            "FAILED", {"source": "DATABASE", "confidence": "AUTHORITATIVE"}, "PROVIDER_TIMEOUT", True,
        ),
        (
            "FAILED", "skill_mechanics",
            {"code": "COMBAT_SKILLKIT_AI_FAILED", "stage": "skill_mechanics", "reason_code": "PROVIDER_RATE_LIMITED", "details": {"failure_category": "provider", "provider_http_status": 429}},
            "FAILED", {"source": "DATABASE", "confidence": "AUTHORITATIVE"}, "PROVIDER_RATE_LIMITED", True,
        ),
        (
            "FAILED", "skill_mechanics",
            {"code": "COMBAT_SKILLKIT_AI_FAILED", "stage": "skill_mechanics", "reason_code": "PROVIDER_REQUEST_FAILED", "details": {"failure_category": "provider", "provider_http_status": 400}},
            "FAILED", {"source": "DATABASE", "confidence": "AUTHORITATIVE"}, "PROVIDER_HTTP_ERROR", True,
        ),
        (
            "FAILED", "skill_mechanics",
            {"code": "COMBAT_SKILLKIT_SKILL_IR_INVALID", "stage": "skill_mechanics", "reason_code": "STAGE_RESPONSE_SCHEMA_INVALID", "details": {"failure_category": "schema_validation", "field_errors": [{"field_path": "skills.support", "error_type": "extra_forbidden", "rule_code": "FIELD_NOT_ALLOWED"}]}},
            "FAILED", {"source": "DATABASE", "confidence": "AUTHORITATIVE"}, "OUTPUT_SCHEMA_INVALID", True,
        ),
        (
            "FAILED", "numeric_constellations",
            {"code": "COMBAT_SKILLKIT_NUMERIC_IR_INVALID", "stage": "numeric_constellations", "reason_code": "STAGE_RESPONSE_SCHEMA_INVALID", "details": {"failure_category": "schema_validation", "field_errors": [{"field_path": "constellations.C6", "error_type": "missing", "rule_code": "CONSTELLATION_REQUIRED"}]}},
            "FAILED", {"source": "DATABASE", "confidence": "AUTHORITATIVE"}, "NUMERIC_CALIBRATION_FAILED", True,
        ),
        (
            "FAILED", "skill_mechanics",
            {"code": "COMBAT_SKILLKIT_DRAFT_REVISION_CONFLICT", "stage": "skill_mechanics", "reason_code": "DRAFT_REVISION_CONFLICT", "details": {}},
            "FAILED", {"source": "DATABASE", "confidence": "AUTHORITATIVE"}, "CAS_CONFLICT", False,
        ),
        (
            "FAILED", "compile",
            {"code": "COMBAT_SKILLKIT_DATABASE_WRITE_FAILED", "stage": "compile", "reason_code": "DATABASE_WRITE_FAILED", "details": {}},
            "FAILED", {"source": "DATABASE", "confidence": "AUTHORITATIVE"}, "DATABASE_WRITE_FAILED", False,
        ),
    ],
)
def test_generation_failure_summary_classifies_provider_schema_numeric_cas_and_database_errors(
    status: str,
    stage: str,
    error: dict,
    effective_status: str,
    evidence: dict,
    expected_category: str,
    resume_available: bool,
) -> None:
    run = _generation_failure_summary_run(status=status, stage=stage, error=error)
    summary = combat_designer_module._generation_failure_summary(
        run,
        effective_status=effective_status,
        status_evidence=evidence,
        resume_available=resume_available,
    )
    assert summary["category"] == expected_category
    assert summary["status"] == "FAILED"
    expected_provider_call = resume_available and expected_category not in {
        "CAS_CONFLICT", "DATABASE_WRITE_FAILED", "PROVIDER_TIMEOUT",
    }
    assert summary["next_action"]["provider_call_may_occur"] is expected_provider_call
    if expected_category == "PROVIDER_TIMEOUT":
        assert summary["next_action"]["kind"] == "CHECK_PROVIDER_STATUS"


def test_generation_failure_summary_keeps_unknown_status_separate_from_failed() -> None:
    run = _generation_failure_summary_run(status="RUNNING", stage="skill_mechanics", error=None)
    summary = combat_designer_module._generation_failure_summary(
        run,
        effective_status="INTERRUPTED_UNKNOWN",
        status_evidence={
            "source": "TERMINAL_WRITE_DIAGNOSTIC",
            "confidence": "VERIFIED",
            "diagnostic_status": "MATCHED",
            "persisted_status": "RUNNING",
        },
        resume_available=False,
    )
    assert summary["status"] == "INTERRUPTED_UNKNOWN"
    assert summary["category"] == "TERMINAL_STATUS_UNKNOWN"
    assert summary["next_action"]["kind"] == "CHECK_STATUS"
    assert summary["next_action"]["provider_call_may_occur"] is False
    assert "失败" not in summary["title"]


def test_generation_failure_summary_is_absent_for_succeeded_runs() -> None:
    run = _generation_failure_summary_run(status="SUCCEEDED", stage="human_review", error=None)
    assert combat_designer_module._generation_failure_summary(
        run,
        effective_status="SUCCEEDED",
        status_evidence={"source": "DATABASE", "confidence": "AUTHORITATIVE"},
        resume_available=False,
    ) is None


def test_failed_generation_get_returns_safe_failure_summary_without_writing_run(tmp_path) -> None:
    service, _ = _service(tmp_path, FakeProvider([]))
    prepared = service._prepare_staged_generation({
        "character_id": CHARACTER_ID,
        "brief": BRIEF,
        "scope": ["all"],
        "workflow_mode": "product_workbench_vnext",
        "generation_contract": "combat_designer_v6_unified",
    })
    run_id = "failure-summary-api-run"
    error = {
        "code": "COMBAT_SKILLKIT_SKILL_IR_INVALID",
        "stage": "skill_mechanics",
        "reason_code": "STAGE_RESPONSE_SCHEMA_INVALID",
        "message": "Safe persisted stage failure.",
        "details": {
            "failure_category": "schema_validation",
            "response_contract": COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
            "field_errors": [{
                "field_path": "skills.support",
                "error_type": "value_error",
                "rule_code": "FREE_ACTIVATION_CONFLICT",
            }],
        },
    }
    with PersistenceUnitOfWork(service.database_path) as unit:
        created = unit.combat_skillkit_generation_runs.create(
            run_id,
            character_id=CHARACTER_ID,
            source_fingerprint=prepared["source_fingerprint"],
            brief=BRIEF,
            character_context=prepared["character_context"],
            provider="deepseek_official",
            model="deepseek-flash",
            scope=["all", "product_workbench_vnext"],
            base_kit=prepared["current_kit"],
            pipeline_version=6,
        )
        failed = unit.combat_skillkit_generation_runs.update(
            run_id,
            expected_revision=created.revision,
            status="FAILED",
            current_stage="skill_mechanics",
            stage_status={
                "core_concept": "SUCCEEDED",
                "skill_mechanics": "FAILED",
                "initial_numeric_design": "NOT_STARTED",
                "numeric_constellations": "NOT_STARTED",
                "compile": "NOT_STARTED",
                "mechanism_validation": "NOT_STARTED",
                "human_review": "NOT_STARTED",
            },
            core_proposal=_concept_payload(),
            error=error,
            audits=[{
                "stage": "skill_mechanics",
                "outcome": "FAILED",
                "attempt_id": "safe-fake-attempt",
                "attempt_kind": "INITIAL_GENERATION",
                "provider": "deepseek_official",
                "model": "deepseek-flash",
                "provider_call_status": "RESPONSE_RECEIVED",
                "attempt_count": 1,
                "retry_count": 0,
                "usage": {"input_tokens": 100, "output_tokens": 25, "total_tokens": 125},
            }],
        )
        expected_revision = failed.revision

    app = create_app(
        database_path=service.database_path,
        combat_designer_service=service,
        generation_mode="offline",
        live_acceptance_enabled=False,
    )
    with TestClient(app) as client:
        observer = sqlite3.connect(service.database_path)
        try:
            observer.execute("PRAGMA query_only=ON")
            data_version_before = observer.execute("PRAGMA data_version").fetchone()[0]
            response = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}")
            data_version_after = observer.execute("PRAGMA data_version").fetchone()[0]
        finally:
            observer.close()
    assert response.status_code == 200
    payload = response.json()
    assert data_version_after == data_version_before
    assert payload["status"] == "FAILED"
    assert payload["failure_summary"]["category"] == "MECHANISM_CONTRACT_INVALID"
    assert payload["failure_summary"]["affected_fields"][0]["label"] == "Support 技能 · 释放契约"
    assert payload["failure_summary"]["impact"]["draft_write_status"] == "NOT_WRITTEN"
    assert payload["failure_summary"]["provider_usage"]["calls"] == 1
    assert "Safe persisted stage failure." not in payload["failure_summary"]["copy_text"]
    assert "API_KEY" not in payload["failure_summary"]["copy_text"]
    with PersistenceUnitOfWork(service.database_path) as unit:
        stored = unit.combat_skillkit_generation_runs.get(run_id)
    assert stored.revision == expected_revision
    assert stored.status == "FAILED"
