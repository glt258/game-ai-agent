"""Isolated fake-provider backend for combat-authoring-product.spec.ts."""

import hashlib
import json
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import time
from decimal import Decimal
from pathlib import Path

import yaml
from fastapi import HTTPException

project_root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(project_root / "src"))
sys.path.insert(0, str(project_root / "tests"))
os.environ.pop("ALONG_STREET_DATA_ROOT", None)

from along_street_resources import data_root
from agents.models import ModelUsage
from agents.provider_protocol import ProviderCompletion
from agents.response_contracts import COMBAT_SKILLKIT_DESIGN_FIRST_MARKDOWN_V1
from agents.errors import ModelTimeoutError
from character_intelligence.combat_skillkit_creative_ir import (
    COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2,
    COMBAT_AUTHORING_SKILL_INTENT_IR_V1,
    COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
    AuthoringConstellation,
    CombatAuthoringDraftV1,
    AuthoringDraftSkill,
    AuthoringNumericEntry,
    CombatAuthoringNumericIRV1,
    constellation_mechanic_binding_fingerprint,
)
from character_intelligence.combat_numeric_references import build_authoring_numeric_catalog
from persistence import PersistenceUnitOfWork
from test_combat_designer_staged_generation import _legacy_mechanics_as_intent, _service
from test_combat_skillkit_compact_generation import _concept_v2, _mechanics_v2, _numeric
from web.app import _diagnostic_log_path, create_app
from web.services.combat_designer import (
    _authoring_finalization_issues,
    _authoring_numeric_audit_history,
)
from web.services.combat_world import LocalCombatWorldAdapter


def _backup_database_read_only(source_path: Path, destination_path: Path) -> None:
    """Copy an opted-in SQLite fixture through a read-only online backup."""

    resolved_source = source_path.resolve(strict=True)
    if not resolved_source.is_file():
        raise FileNotFoundError(f"E2E source database is not a file: {resolved_source}")
    destination_path.parent.mkdir(parents=True, exist_ok=True)
    source = sqlite3.connect(f"{resolved_source.as_uri()}?mode=ro", uri=True)
    try:
        destination = sqlite3.connect(destination_path)
        try:
            source.backup(destination)
        finally:
            destination.close()
    finally:
        source.close()


concept = _concept_v2()
mechanics = _mechanics_v2()
proposal = mechanics.model_dump(mode="json")
proposal.pop("mechanic_program")
# Authoring IR V1 does not carry the compiler's dynamic-resource metadata.
proposal.pop("dynamic_resource_scaling_version", None)
proposal["schema_version"] = "combat_skillkit_authoring_ir_v1"
proposal["mechanism_notes"] = ["延迟结算待验证"]
numeric = _numeric(concept, mechanics)


def _p1_constellations() -> list[dict]:
    """Six explicit relationships for isolated product review, never production data."""
    definitions = [
        ("C1", "霜击回响", "普通攻击命中时，追加独立伤害并提高回响倍率。", "attack_echo", "multiply_parameter", "echo_damage", "1.2"),
        ("C2", "采样增量", "E 使用时获得霜势，命座增加本次获取量。", "e_gain", "add_parameter", "review_resource_gain", "1"),
        ("C3", "技艺进阶", "按既有编译规则提升技能等级。", "q_guard", "set_trigger_limit", None, None),
        ("C4", "护印疗愈", "护印状态变化时为自身提供独立治疗，命座提高治疗量。", "guard_heal", "multiply_parameter", "review_heal", "1.3"),
        ("C5", "霜势回转", "Q 命中时减少 E 的冷却；命座增加减冷却秒数。", "q_reduce_e", "add_parameter", "review_cooldown", "1"),
        ("C6", "协奏复响", "合法支援切入时追加一次协奏伤害，命座允许此规则最多触发两次。", "support_echo", "set_trigger_limit", None, None),
    ]
    result = []
    for identity, name, effect, rule_id, operation, parameter_id, value in definitions:
        if identity == "C3":
            # C3's level progression is assembled by the existing compiler;
            # model-authored effects or modifiers are forbidden by the contract.
            result.append({"id": identity, "name": name, "effect": ""})
            continue
        modifier = {"modifier_id": f"review_{identity.lower()}", "constellation_id": identity, "rule_id": rule_id, "operation": operation}
        modifier.update({"trigger_limit": 2} if operation == "set_trigger_limit" else {"parameter_id": parameter_id, "value": value})
        payload = {"id": identity, "name": name, "effect": effect, "mechanic_modifiers": [modifier]}
        payload["mechanic_binding_fingerprint"] = constellation_mechanic_binding_fingerprint(AuthoringConstellation.model_validate(payload))
        result.append(payload)
    return result


def _p1_mechanic_program() -> dict:
    def condition(slot):
        return [{"condition_id": f"from_{slot}", "expression": {"operator": "skill_slot", "expected_skill_slot": slot, "actor_scope": "source"}}]
    def effect(identity, parameter, kind="damage"):
        return {"operation_id": identity, "operation": "emit_effect", "effect": {"effect_id": identity, "effect_type": kind, "target": "owner" if kind == "heal" else "target", "amount_parameter_id": parameter, "unit": "flat" if kind == "heal" else "percent_atk"}}
    def rule(identity, event, operations, slot=None):
        return {"rule_id": identity, "event_type": event, "conditions": condition(slot) if slot else [], "operations": operations, "actor_scope": "owner", "max_triggers": 1}
    return {
        "schema_version": "generic_mechanic_proposal_v1",
        "states": [{"state_id": "review_guard", "state_type": "boolean", "lifecycle": "event_bound", "expires_on_event": "actor_switched"}],
        "parameters": [
            {"parameter_id": identity, "purpose": purpose, "unit": unit}
            for identity, purpose, unit in [
                ("echo_damage", "普攻回响伤害倍率", "percent_atk"),
                ("review_resource_gain", "E 的霜势获取量", "resource_units"),
                ("review_heal", "护印疗愈量", "flat"),
                ("review_cooldown", "Q 命中后的减冷却秒数", "seconds"),
                ("support_echo_damage", "支援协奏伤害倍率", "percent_atk"),
            ]
        ],
        "rules": [
            rule("attack_echo", "direct_hit", [effect("review_attack_hit", "echo_damage")], "basic_attack"),
            rule("e_gain", "skill_used", [{"operation_id": "review_gain", "operation": "resource_delta", "resource_id": "frost_momentum", "amount_parameter_id": "review_resource_gain", "direction": "gain"}], "e"),
            rule("q_guard", "direct_hit", [{"operation_id": "review_guard_create", "operation": "state_create", "state_id": "review_guard", "source_field": "source_actor_id"}], "q"),
            {**rule("guard_heal", "state_changed", [effect("review_guard_heal", "review_heal", "heal")]),
             "conditions": [{"condition_id": "has_guard", "expression": {"operator": "state_exists", "state_id": "review_guard"}}]},
            rule("q_reduce_e", "direct_hit", [{"operation_id": "review_reduce_e", "operation": "cooldown_adjust", "skill_slot": "e", "amount_parameter_id": "review_cooldown", "direction": "decrease"}], "q"),
            rule("support_echo", "support_switch", [effect("review_support_hit", "support_echo_damage")], "support"),
        ],
    }


def _integrated_numeric_proposal(authoring_payload: dict) -> dict:
    """Return target-bound Fake Provider values for Stage B or Stage C."""

    targets = authoring_payload.get("numeric_targets")
    if not isinstance(targets, list):
        raise AssertionError("Integrated numeric E2E requires the current target directory.")
    is_calibration = authoring_payload.get("design_phase") == "stage_c_numeric_calibration"
    initial = authoring_payload.get("initial_numeric_design") if is_calibration else None
    initial_values = {
        item.get("target_id"): item
        for item in initial.get("values", [])
        if isinstance(item, dict) and isinstance(item.get("target_id"), str)
    } if isinstance(initial, dict) and isinstance(initial.get("values"), list) else {}
    entries = []
    rationales = []
    calibration_changes = []
    for target in targets:
        target_id = target.get("key") if isinstance(target, dict) else None
        if not isinstance(target_id, str):
            raise AssertionError("Integrated numeric E2E received a target without an ID.")
        baseline = initial_values.get(target_id)
        value = baseline.get("value") if baseline else numeric.values.get(target_id)
        if value is None:
            unit = target.get("unit")
            value = "2" if unit == "charges" else "30" if unit == "resource_units" else "10" if unit == "seconds" else "100"
        if is_calibration and target.get("calibration_role") == "BALANCE" and not calibration_changes:
            before = Decimal(str(value))
            value = str(before + Decimal("5"))
            calibration_changes.append({
                "target_id": target_id,
                "before": str(before),
                "after": value,
                "reason": "离线测试数据：验证用户能够选择单项平衡校准。",
                "affected_design": str(target.get("purpose", target_id))[:320],
                "mechanism_impact": "NONE",
            })
        entry = {
            "authoring_id": target_id,
            "target_id": target_id,
            "target_fingerprint": baseline.get("target_fingerprint") if baseline else None,
            "label": str(target.get("purpose", target_id))[:120],
            "value": str(value),
            "unit": target.get("unit", "flat"),
        }
        if (
            is_calibration
            and target.get("growth_curve_id") == "CUSTOM_CURVE_REQUIRED"
        ):
            # This isolated fixture has no selected Canon growth curve. Supply a
            # deterministic, representable custom curve so Stage C can exercise
            # the same required growth contract as a real calibration response.
            base_value = Decimal(str(value))
            factors = [
                Decimal("1") + Decimal(level - 1) / Decimal("10")
                for level in range(1, 16)
            ]
            entry["level_values"] = [
                str(base_value * factor) for factor in factors
            ]
        entries.append(entry)
        rationales.append({
            "authoring_id": target_id,
            "purpose": entry["label"],
            "role_fit": "合成数据：符合当前角色定位。",
            "relative_strength": "合成数据：按照当前目标作比较。",
            "growth_basis": "合成数据：沿用现有成长契约。",
            "rotation_impact": "合成数据：不改变循环。",
            "balance_risk": "合成数据：留待人工审核。",
        })
    if isinstance(initial, dict):
        constellations = initial.get("constellations", [])
    else:
        constellations = []
        for item in numeric.constellations:
            payload = {
                "id": item.id,
                "name": item.name,
                "effect": "" if item.id == "C3" else item.effect,
                "q_mode_overrides": [mode.model_dump(mode="json") for mode in item.q_mode_overrides],
                "target_reassignment_on_invalidation": False,
                "axis_followup": item.axis_followup.model_dump(mode="json") if item.axis_followup else None,
                "mechanic_modifiers": [modifier.model_dump(mode="json") for modifier in item.mechanic_modifiers],
            }
            constellation = AuthoringConstellation.model_validate(payload)
            binding = constellation_mechanic_binding_fingerprint(constellation)
            if binding is not None:
                payload["mechanic_binding_fingerprint"] = binding
            constellations.append(payload)
        if "attack_echo" in json.dumps(authoring_payload, ensure_ascii=False):
            constellations = _p1_constellations()
    q_damage_targets = [
        target.get("key")
        for target in targets
        if isinstance(target, dict)
        and isinstance(target.get("key"), str)
        and target["key"].startswith("damage_q_")
    ]
    if q_damage_targets:
        c6 = next(
            (item for item in constellations if isinstance(item, dict) and item.get("id") == "C6"),
            None,
        )
        followup = c6.get("axis_followup") if isinstance(c6, dict) else None
        if isinstance(followup, dict):
            followup["source_target_id"] = q_damage_targets[0]
            constellation = AuthoringConstellation.model_validate(c6)
            binding = constellation_mechanic_binding_fingerprint(constellation)
            if binding is not None:
                c6["mechanic_binding_fingerprint"] = binding
    return {
        "schema_version": COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2,
        "values": entries,
        "constellations": constellations,
        "rotations": [],
        "design_basis": {
            "summary": "合成角色完整技能数值设计。",
            "role_assessment": "合成定位。",
            "relative_strength_assessment": "合成比较。",
            "resource_loop_assessment": "合成资源循环检查。",
            "output_contribution_assessment": "合成输出检查。",
            "growth_assessment": "合成成长检查。",
            "constellation_assessment": "合成命座检查。",
            "parameter_rationales": rationales,
            "calibration_changes": calibration_changes,
            "mechanism_adjustment_suggestions": [],
        },
    }


def _vnext_numeric_proposal(authoring_payload: dict) -> dict:
    """Return fixture values only for explicitly required, catalogued targets."""

    coverage = authoring_payload.get("required_numeric_coverage")
    catalog = authoring_payload.get("mechanism_reference_catalog")
    required_ids = coverage.get("required_target_ids") if isinstance(coverage, dict) else None
    targets = catalog.get("targets") if isinstance(catalog, dict) else None
    if not isinstance(required_ids, list) or not isinstance(targets, list):
        raise AssertionError("VNext numeric E2E requires the current coverage contract and target catalog.")
    targets_by_id = {
        target["key"]: target
        for target in targets
        if isinstance(target, dict) and isinstance(target.get("key"), str)
    }
    missing_catalog_ids = [target_id for target_id in required_ids if target_id not in targets_by_id]
    if missing_catalog_ids:
        raise AssertionError(f"VNext fixture cannot invent uncatalogued numeric targets: {missing_catalog_ids}")

    entries = []
    rationales = []
    ordered_ids = sorted(required_ids, key=lambda target_id: (not target_id.startswith("damage_e_"), target_id))
    for target_id in ordered_ids:
        target = targets_by_id[target_id]
        allowed_units = target.get("allowed_units")
        if not isinstance(allowed_units, list) or not allowed_units:
            raise AssertionError(f"VNext target {target_id} has no unit approved by the catalog.")
        kind = target.get("kind")
        preferred_unit = (
            "percent_atk" if kind in {"damage", "heal", "shield"} else
            "resource_units" if kind in {"resource_cap", "resource_gain", "resource_spend"} else
            target.get("unit")
        )
        unit = preferred_unit if preferred_unit in allowed_units else allowed_units[0]
        if unit == "seconds":
            value = Decimal("10")
        elif unit == "charges":
            value = Decimal("2")
        elif unit == "resource_units":
            value = Decimal("6") if kind == "resource_cap" else Decimal("2")
        else:
            value = Decimal("120") if target_id.startswith("damage_e_") else Decimal("100")

        is_e_damage = target_id.startswith("damage_e_")
        authoring_id = "e_damage" if is_e_damage else target_id
        if len(authoring_id) > 80:
            authoring_id = f"fixture_target_{hashlib.sha256(target_id.encode()).hexdigest()[:16]}"
        label = "E伤害倍率" if is_e_damage else str(target.get("purpose", target_id))[:120]
        entry = {
            "authoring_id": authoring_id,
            "target_id": target_id,
            "target_fingerprint": target.get("source_fingerprint"),
            "label": label,
            "value": str(value),
            "unit": unit,
        }
        if target.get("growth_policy") == "REQUIRED":
            entry["level_12"] = "200" if is_e_damage else str(value * Decimal("1.5"))
            entry["level_15"] = "225" if is_e_damage else str(value * Decimal("2"))
        entries.append(entry)
        rationales.append({
            "authoring_id": authoring_id,
            "purpose": label,
            "role_fit": "离线合成数据；不构成平衡结论。",
            "relative_strength": "仅验证已声明目标的端到端绑定。",
            "growth_basis": "按测试夹具提供的成长锚点验证结构。",
            "rotation_impact": "不推断战斗循环或伤害占比。",
            "balance_risk": "必须由策划审核，不代表真实建议。",
        })

    return {
        "schema_version": COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2,
        "values": entries,
        "constellations": [],
        "rotations": [],
        "design_basis": {
            "summary": "Fake Provider 只为现有必需目标提供离线结构验证值。",
            "role_assessment": "测试数据，不评价角色定位。",
            "relative_strength_assessment": "测试数据，不作角色间强度比较。",
            "resource_loop_assessment": "只核对目录中已声明的资源目标。",
            "output_contribution_assessment": "无可执行循环证据，不计算伤害占比。",
            "growth_assessment": "仅验证当前目标的成长字段契约。",
            "constellation_assessment": "数值提案不修改命座。",
            "balance_risks": ["Fake Provider 不代表真实模型的数值质量。"],
            "calculation_limits": ["合成值不能用于正式战斗或平衡判断。"],
            "parameter_rationales": rationales,
        },
    }


class FakeAuthoringProvider:
    def __init__(self):
        self.calls = 0
        self.fail_next_call = False
        self.partial = False
        self.numeric_partial = False
        self.repair_acceptance = False
        self.repair_sequence_attempts = 0

    def complete(self, **request):
        self.calls += 1
        if self.fail_next_call:
            self.fail_next_call = False
            raise ModelTimeoutError("Fake Provider recovery failure for local verification")
        text = json.dumps(request.get("messages", []), ensure_ascii=False)
        if "REPAIR_SEQUENCE_SCENARIO" in text and "combat_authoring_skill_ir_v1" not in text:
            self.partial = "PARTIAL_SCENARIO" in text
            self.numeric_partial = False
            self.repair_acceptance = False
            self.repair_sequence_attempts = 0
        authoring_payload = None
        request_messages = request.get("messages")
        if isinstance(request_messages, list) and request_messages:
            last_message = request_messages[-1]
            if isinstance(last_message, dict) and isinstance(last_message.get("content"), str):
                try:
                    authoring_payload = json.loads(last_message["content"])
                except json.JSONDecodeError:
                    authoring_payload = None
        if getattr(request.get("response_contract"), "name", None) == COMBAT_SKILLKIT_DESIGN_FIRST_MARKDOWN_V1:
            return ProviderCompletion(
                text=(
                    "# Fake Provider 策划方案\n\n"
                    "> 角色定位：基础循环不依赖命座即可独立循环。\n\n"
                    "## 一、核心玩法\n以明确的输入、时序和队友协同完成一套可审核的技能设计。\n\n"
                    "## 被动\n观察战场变化并提供协同窗口。\n"
                    "## 普攻｜折返\n建立后续技能可利用的机会。\n"
                    "## E 技能：借位\n创造一次明确的战术位置变化。\n"
                    "## Q\n消耗已创建的机会完成兑现。\n"
                    "## Support（支援技）\n合法支援切换后为队友提供保护。\n"
                    "## 联动与操作\n使用 E 调整位置，再用 Q 兑现。\n"
                ),
                finish_reason="stop",
                usage=ModelUsage(input_tokens=120, output_tokens=160, total_tokens=280),
                request_id="offline-design-first",
                http_status=200,
            )
        proposal_scope = (
            authoring_payload.get("proposal_scope")
            if isinstance(authoring_payload, dict)
            else None
        )
        if "combat_authoring_name_ir_v1" in text:
            if isinstance(authoring_payload, dict) and authoring_payload.get("preference") == "FAKE_TIMEOUT_SCENARIO":
                raise ModelTimeoutError("Fake Provider naming timeout for local verification")
            target_type = authoring_payload.get("target_type") if isinstance(authoring_payload, dict) else "skill"
            target_id = authoring_payload.get("target_id") if isinstance(authoring_payload, dict) else None
            target_content = authoring_payload.get("target_content", []) if isinstance(authoring_payload, dict) else []
            target_ids = [item.get("target_id") for item in target_content if isinstance(item, dict)]
            complete_vnext_fixture = (
                isinstance(authoring_payload, dict)
                and authoring_payload.get("character_name") == "定稿测试角色"
            )
            if isinstance(authoring_payload, dict) and authoring_payload.get("preference") == "FAKE_INVALID_NAME_SCENARIO":
                candidate_names = ["待命名", "技能名称", "方案3"]
            elif complete_vnext_fixture and target_type in {"skill", "skill_group"}:
                candidate_names = ["借过", "燕返", "Encore"]
            else:
                candidate_names = ["借过", "燕返", "Encore"] if target_type in {"skill", "skill_group"} else ["霜律·第一拍", "银弦折光", "白昼协奏"]
            items = []
            for target in target_ids:
                if complete_vnext_fixture and target_type in {"constellation", "constellation_group"}:
                    candidates_for_target = {
                        "C1": ["白昼起奏", "白昼回声", "白昼协奏"],
                        "C2": ["流光序曲", "昼光节奏", "晴昼回响"],
                        "C3": ["霜花映日", "银弦初鸣", "琉璃流萤"],
                        "C4": ["霜律第一拍", "冰川旧梦", "折枝余韵"],
                        "C5": ["归途鸣响", "万象同调", "远风寄信"],
                        "C6": ["终章长歌", "银弦折光", "雾凇明月"],
                    }.get(str(target), candidate_names)
                else:
                    candidates_for_target = candidate_names
                candidates = [
                    {
                        "name": (
                            name
                            if complete_vnext_fixture
                            else f"{name}{str(target).replace('_', '')}"
                            if target_type in {"skill", "skill_group"}
                            else f"{name}·{target}"
                        ),
                        "rationale": f"结合 {target} 的机制意象与角色主题。",
                        "style": "音乐与艺术",
                        "theme_association": "节拍、晶裂与明亮的演出感",
                    }
                    for name in candidates_for_target
                ]
                items.append({"target_id": target, "candidates": candidates})
            result = {
                "schema_version": "combat_authoring_name_ir_v1",
                "target_type": target_type,
                "target_id": target_id,
                "items": items,
            }
        elif (
            isinstance(authoring_payload, dict)
            and authoring_payload.get("instruction") == "V6_TYPED_REVIEW_GATE_E2E"
            and COMBAT_AUTHORING_SKILL_INTENT_IR_V1 in text
        ):
            slot = authoring_payload["target_slot"]
            saved_skill = authoring_payload["existing_draft"]["skills"][slot]["typed_mechanic"]
            skill = _legacy_mechanics_as_intent({"skills": {slot: saved_skill}})["skills"][slot]
            # Regression fixture mirrors the saved live failure: prose claims
            # an extra trigger and refund while Typed actions stay unchanged.
            skill["description"] = "霜线存续期间再次命中可以提前引爆霜线，并返还此次消耗的全部资源。"
            result = {"schema_version": COMBAT_AUTHORING_SKILL_INTENT_IR_V1, "slot": slot, "skill": skill}
        elif (
            isinstance(authoring_payload, dict)
            and authoring_payload.get("instruction") == "离线验收：调整 E 说明，保留机制。"
            and COMBAT_AUTHORING_SKILL_INTENT_IR_V1 in text
        ):
            slot = authoring_payload["target_slot"]
            saved_skill = authoring_payload["existing_draft"]["skills"][slot]["typed_mechanic"]
            skill = _legacy_mechanics_as_intent({"skills": {slot: saved_skill}})["skills"][slot]
            skill["description"] = "隔离测试：修订后的 E 技能说明。"
            result = {"schema_version": COMBAT_AUTHORING_SKILL_INTENT_IR_V1, "slot": slot, "skill": skill}
        elif (
            isinstance(authoring_payload, dict)
            and authoring_payload.get("instruction") == "离线验收：移除 E 的共享状态动作。"
            and COMBAT_AUTHORING_SKILL_INTENT_IR_V1 in text
        ):
            slot = authoring_payload["target_slot"]
            saved_skill = authoring_payload["existing_draft"]["skills"][slot]["typed_mechanic"]
            skill = _legacy_mechanics_as_intent({"skills": {slot: saved_skill}})["skills"][slot]
            dependency_context = authoring_payload.get("revision_dependency_context", {})
            protected_state = next((
                item for item in dependency_context.get("protected_dependencies", [])
                if item.get("namespace") == "state"
                and any(action.get("kind") == "state_apply" for action in item.get("target_actions", []))
            ), None)
            state_id = protected_state.get("reference_id", "second_beat") if isinstance(protected_state, dict) else "second_beat"
            state_label = protected_state.get("reference_label", "共享状态") if isinstance(protected_state, dict) else "共享状态"
            skill["description"] = f"{state_label}存续期间再次命中可以引爆并刷新。"
            skill["actions"] = [
                action for action in skill["actions"]
                if not (
                    action.get("kind") == "state_apply"
                    and (action.get("state") or {}).get("id") == state_id
                )
            ]
            result = {"schema_version": COMBAT_AUTHORING_SKILL_INTENT_IR_V1, "slot": slot, "skill": skill}
        elif COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1 in text:
            recovery_scope = authoring_payload.get("recovery_scope", {}) if isinstance(authoring_payload, dict) else {}
            source_ids = authoring_payload.get("reserved_state_ids_by_source_index", {}) if isinstance(authoring_payload, dict) else {}
            recovery_character = concept.model_dump(mode="json")
            if isinstance(authoring_payload, dict):
                # Stage B V6 carries the approved concept under ``core_concept``;
                # historical recovery uses ``stage_a_core_concept``. The fake
                # must follow either real contract so a copied Draft's Resource
                # IDs are not replaced by the synthetic default.
                current_concept = authoring_payload.get("stage_a_core_concept")
                if not isinstance(current_concept, dict):
                    current_concept = authoring_payload.get("core_concept")
                if isinstance(current_concept, dict):
                    recovery_character = current_concept
            resources = recovery_character.get("resources", []) if isinstance(recovery_character, dict) else []
            resource = next((item for item in resources if isinstance(item, dict) and "e" in item.get("gained_by_slots", [])), None)
            state_id = next(iter(source_ids.values()), None) if isinstance(source_ids, dict) else None

            def recovery_action(kind, trigger_text, *, timing="direct_hit", target="enemy", **fields):
                return {
                    "kind": kind,
                    "timing_intent": timing,
                    "trigger_text": trigger_text,
                    "target": target,
                    "detail": trigger_text,
                    **fields,
                }

            def recovery_skill(slot, actions, *, no_skill=False):
                if no_skill:
                    return {"status": "NO_SKILL"}
                return {
                    "status": "DEFINED",
                    "name": f"合成建议{slot}",
                    "description": f"{slot} 的合成机制建议。",
                    "input_type": "direct_action",
                    "trigger": "技能触发时。",
                    "role_in_loop": "build" if slot in {"basic_attack", "e"} else "payoff",
                    "activation_cost_mode": "COOLDOWN" if slot in {"e", "q"} else None,
                    "actions": actions,
                    "modes": [],
                    "reactive_damage": [],
                    "numeric_fields": (
                        ["cooldown_seconds"] if slot in {"e", "q"}
                        else ["action_time_seconds"] if slot == "basic_attack"
                        else []
                    ),
                }

            damage = lambda label: recovery_action("damage", label, unit="percent_atk")
            e_actions = [damage("E 命中产生伤害")]
            q_actions = [damage("Q 命中产生伤害")]
            basic_actions = [damage("普通攻击命中")]
            if resource:
                basic_actions.append(recovery_action(
                    "resource_gain", "普通攻击命中后获得资源", target="self",
                    resource={"namespace": "resource", "id": resource["resource_id"]},
                ))
                e_actions.append(recovery_action(
                    "resource_gain", "E 命中后获得资源", target="self",
                    resource={"namespace": "resource", "id": resource["resource_id"]},
                ))
                q_actions.append(recovery_action(
                    "resource_spend", "Q 命中时消耗资源", target="self",
                    resource={"namespace": "resource", "id": resource["resource_id"]},
                ))
            state_definitions = []
            is_authoring_bridge = (
                isinstance(authoring_payload, dict)
                and isinstance(authoring_payload.get("authoring_bridge_scope"), dict)
            )
            if state_id is None and not recovery_scope and not is_authoring_bridge:
                # The isolated new-character Stage B fixture must exercise a
                # generated state reference instead of returning empty State IR.
                state_id = "fake_frost_window"
            if state_id:
                state_ref = {"namespace": "state", "id": state_id}
                state_definitions = [{
                    "state": state_ref,
                    "name": "合成状态",
                    "purpose": "由 E 创建并可由 Q 消费。",
                    "lifecycle": "persistent",
                }]
                basic_actions.append(recovery_action(
                    "state_apply", "普通攻击命中后施加状态", state=state_ref,
                    state_operation="create_after_direct_hit",
                ))
                e_actions.append(recovery_action(
                    "state_apply", "E 命中后施加状态", state=state_ref,
                    state_operation="create_after_direct_hit",
                ))
                q_actions.append(recovery_action(
                    "state_consume", "Q 命中时消费状态", state=state_ref,
                    state_operation="consume_on_direct_hit",
                ))
            r_status = recovery_scope.get("r_status") if isinstance(recovery_scope, dict) else None
            result = {
                "schema_version": COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
                "skills": {
                    "basic_attack": recovery_skill("basic_attack", basic_actions),
                    "passive": recovery_skill("passive", [damage("被动命中")]),
                    "e": recovery_skill("e", e_actions),
                    "q": recovery_skill("q", q_actions),
                    "support": recovery_skill("support", [recovery_action(
                        "team_followup", "跨行动延迟协同", timing=None, target="team",
                        runtime_gap="当前 Runtime 尚不能表达跨行动延迟结算。",
                    )]),
                    "r": recovery_skill("r", [damage("R 命中")], no_skill=r_status == "NO_SKILL"),
                },
                "states": state_definitions,
                "mechanism_notes": [],
                "mechanic_program": None,
            }
            if "NEW_CHARACTER_P1" in text:
                result["mechanic_program"] = _p1_mechanic_program()
        elif (
            isinstance(authoring_payload, dict)
            and authoring_payload.get("design_phase") in {
                "stage_b_initial_numeric_design",
                "stage_c_numeric_calibration",
            }
        ):
            result = _integrated_numeric_proposal(authoring_payload)
        elif (
            "combat_authoring_numeric_ir_v1" in text
            or COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2 in text
            or "设计 C1–C6" in text
            or "设计数值与成长" in text
        ):
            def with_design_basis(numeric: dict) -> dict:
                numeric["schema_version"] = COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2
                numeric["design_basis"] = {
                    "summary": "离线 Fake Provider 测试用待审假设。",
                    "role_assessment": "仅用于验证契约，不作角色平衡结论。",
                    "relative_strength_assessment": "没有真实模型评估。",
                    "resource_loop_assessment": "按测试数据中的已保存资源规则。",
                    "output_contribution_assessment": "缺少可执行循环，不计算伤害占比。",
                    "growth_assessment": "仅检查数值字段能被审核。",
                    "constellation_assessment": "不修改命座机制。",
                    "balance_risks": ["Fake Provider 不提供真实平衡结论。"],
                    "calculation_limits": ["没有可执行输出循环。"],
                    "parameter_rationales": [
                        {
                            "authoring_id": item["authoring_id"],
                            "purpose": "测试已保存机制的参数映射。",
                            "role_fit": "不推断测试角色定位。",
                            "relative_strength": "仅为测试数据。",
                            "growth_basis": "以响应中的等级值作为测试输入。",
                            "rotation_impact": "不计算循环占比。",
                            "balance_risk": "需要人工评估。",
                        }
                        for item in numeric.get("values", [])
                    ],
                }
                return numeric

            if "PROVIDER_TIMEOUT_SCENARIO" in text and proposal_scope != "constellations":
                raise ModelTimeoutError("Fake Provider timeout for local verification")
            if proposal_scope == "constellations":
                redesign_existing = isinstance(authoring_payload, dict) and authoring_payload.get("redesign_existing") is True
                constellation_name = "重设计命座" if redesign_existing else "命座"
                constellation_effect = "重设计后的机制" if redesign_existing else "命座效果"
                result = {
                    "schema_version": "combat_authoring_numeric_ir_v1",
                    "values": [],
                    "constellations": [{"id": f"C{i}", "name": f"{constellation_name}{i}", "effect": f"{constellation_effect}{i}"} for i in range(1, 7)],
                    "rotations": [],
                }
                return ProviderCompletion(text=json.dumps(result, ensure_ascii=False), finish_reason="stop", usage=ModelUsage(input_tokens=100, output_tokens=50, total_tokens=150), request_id="offline", http_status=200)
            if proposal_scope == "numbers":
                if "VNext完整数值覆盖测试" in str(authoring_payload.get("brief", "")):
                    result = _vnext_numeric_proposal(authoring_payload)
                else:
                    result = with_design_basis({
                        "schema_version": "combat_authoring_numeric_ir_v1",
                        "values": [{"authoring_id": "e_damage", "label": "E伤害倍率", "value": "120", "unit": "%", "level_12": "200", "level_15": "225"}],
                        "constellations": [],
                        "rotations": [],
                    })
                return ProviderCompletion(text=json.dumps(result, ensure_ascii=False), finish_reason="stop", usage=ModelUsage(input_tokens=100, output_tokens=50, total_tokens=150), request_id="offline", http_status=200)
            target_constellation = re.search(r'target_constellation_id\\?"?\s*:\\?"?(C[1-6])', text)
            target_value = re.search(r'target_authoring_id\\?"?\s*:\\?"?([a-z][a-z0-9_]{1,79})', text)
            if target_value is not None and target_value.group(1) == "null":
                target_value = None
            if target_constellation:
                result = {
                    "schema_version": "combat_authoring_numeric_ir_v1",
                    "values": [],
                    "constellations": [{"id": target_constellation.group(1), "name": f"{target_constellation.group(1)} revised", "effect": "Scoped local constellation proposal"}],
                    "rotations": [],
                }
                return ProviderCompletion(text=json.dumps(result, ensure_ascii=False), finish_reason="stop", usage=ModelUsage(input_tokens=100, output_tokens=50, total_tokens=150), request_id="offline", http_status=200)
            if target_value:
                result = with_design_basis({
                    "schema_version": "combat_authoring_numeric_ir_v1",
                    "values": [{"authoring_id": target_value.group(1), "label": "Scoped revised value", "value": "125", "unit": "%", "level_12": "205", "level_15": "225"}],
                    "constellations": [],
                    "rotations": [],
                })
                return ProviderCompletion(text=json.dumps(result, ensure_ascii=False), finish_reason="stop", usage=ModelUsage(input_tokens=100, output_tokens=50, total_tokens=150), request_id="offline", http_status=200)
            result = with_design_basis({
                "schema_version": "combat_authoring_numeric_ir_v1",
                "values": [{"authoring_id": "e_damage", "label": "E伤害", "value": "120", "unit": "%", "level_12": "200", "level_15": "225"}],
                "constellations": [{"id": f"C{i}", "name": f"命座{i}", "effect": f"命座效果{i}"} for i in range(1, 7)],
                "rotations": ["普攻接E"],
            })
        elif "combat_authoring_skill_ir_v1" in text:
            match = re.search(r"target_slot[^a-z]+(basic_attack|passive|support|e|q|r)", text)
            slot = match.group(1) if match else ("support" if "support" in text else "e")
            skill = dict(proposal["skills"][slot])
            skill["description"] = f"AI修改后的{slot}技能设计"
            if "REPAIR_SEQUENCE_SCENARIO" in text:
                if "previous_skill_proposal" not in text:
                    self.repair_sequence_attempts += 1
                version = chr(ord("A") + self.repair_sequence_attempts - 1)
                skill["description"] = f"隔离修复方案 {version} · {slot} 技能"
            result = {"schema_version": "combat_authoring_skill_ir_v1", "slot": slot, "skill": skill}
        elif "combat skillkit v2" in text.lower() or "combat_skillkit_v2" in text.lower():
            request_payload = json.loads(request["messages"][-1]["content"])
            result = json.loads(json.dumps(request_payload["current_skillkit"]))
            result["skills"]["e"].update({
                "status": "DEFINED",
                "name": "Fake Provider E",
                "description": "Fake Provider E replacement",
                "input_type": "press",
                "cooldown_seconds": 6,
                "effects": [{
                    "effect_id": "fake_e_direct_hit",
                    "event": "on_use",
                    "operation": "damage",
                    "target": "enemy",
                    "amount": 100,
                    "unit": "percent_atk",
                    "source": {"owner_actor_id": result["character_id"], "source_skill_id": f"{result['character_id']}_e"},
                    "once_per_action": True,
                    "details": {"fixture_only": True},
                }],
            })
            result["skills"]["q"]["description"] = "Fake Provider out-of-scope change"
        elif "combat_skillkit_numeric_ir_v2" in text:
            result = numeric.model_dump(mode="json")
            if not isinstance(authoring_payload, dict):
                raise AssertionError("Fake Stage C requires its structured authoring payload.")
            targets = authoring_payload.get("numeric_targets")
            if not isinstance(targets, list) or not all(
                isinstance(target, dict)
                and isinstance(target.get("key"), str)
                and isinstance(target.get("unit"), str)
                and isinstance(target.get("field_path"), str)
                for target in targets
            ):
                raise AssertionError("Fake Stage C requires the current numeric target catalog.")
            # Rebind the deterministic Fake Provider values to the exact target
            # IDs compiled from this run's Stage B response. The fixed global
            # fixture's IDs are not valid when Stage B produces different action IDs.
            result["values"] = {}
            for target in targets:
                field_path = target["field_path"]
                unit = target["unit"]
                if unit == "charges":
                    value = "2"
                elif unit in {"percent_atk", "resource_units"}:
                    value = "30"
                elif unit == "flat":
                    value = "100"
                elif any(marker in field_path for marker in (
                    "cooldown", "duration", "window", "gap", "action_time", "axis_duration",
                )):
                    value = "10"
                else:
                    value = "100"
                result["values"][target["key"]] = value
            q_damage_targets = [
                target["key"] for target in targets
                if target["key"].startswith("damage_q_")
            ]
            if q_damage_targets:
                c6_followup = result["constellations"][5].get("axis_followup")
                if isinstance(c6_followup, dict):
                    c6_followup["source_target_id"] = q_damage_targets[0]
            if authoring_payload.get("standard_growth_curve") is None:
                growth_target_ids = authoring_payload.get("growth_target_ids")
                if not isinstance(growth_target_ids, list) or not all(
                    isinstance(target_id, str) and target_id
                    for target_id in growth_target_ids
                ):
                    raise AssertionError(
                        "Fake Stage C requires explicit growth target IDs when no standard curve exists."
                    )
                if growth_target_ids:
                    # These anchors mirror the existing offline fixture curve
                    # used by tests._service; they are test data, not balance
                    # recommendations or production defaults.
                    result["growth_curve_overrides"] = [{
                        "curve_id": "fake_fixture_growth_curve",
                        "target_ids": growth_target_ids,
                        "anchors": [
                            {"level": 6, "factor": "1.5"},
                            {"level": 12, "factor": "2.1"},
                            {"level": 15, "factor": "2.4"},
                        ],
                    }]
            if self.numeric_partial:
                result["values"].pop(next(iter(result["values"])))
        elif "combat_skillkit_authoring_ir_v1" in text:
            result = json.loads(json.dumps(proposal))
            if self.partial:
                result["skills"].pop("support", None)
            if self.repair_acceptance:
                result["skills"]["e"]["description"] = ""
        else:
            self.partial = (
                ("PARTIAL_SCENARIO" in text and "NUMERIC_PARTIAL_SCENARIO" not in text)
                or "REPAIR_ACCEPTANCE_REMAINDER" in text
            )
            self.numeric_partial = "NUMERIC_PARTIAL_SCENARIO" in text
            self.repair_acceptance = any(marker in text for marker in (
                "REPAIR_ACCEPTANCE_SCENARIO",
                "REPAIR_ACCEPTANCE_REMAINDER",
            ))
            if "CANCEL_SCENARIO" in text:
                # Keep the first core-concept response in flight long enough for
                # the browser test to issue cancellation. Stage B omits the brief.
                time.sleep(4)
            result = concept.model_dump(mode="json")
            brief = authoring_payload.get("brief") if isinstance(authoring_payload, dict) else None
            if isinstance(brief, str) and "CREATIVE_BRIEF_PROVIDER_ECHO" in brief:
                digest = hashlib.sha256(brief.encode("utf-8")).hexdigest()
                result["team_synergy"]["effect"] = f"FAKE_BRIEF_SHA256:{digest}"
        return ProviderCompletion(
            text=json.dumps(result, ensure_ascii=False),
            finish_reason="stop",
            usage=ModelUsage(input_tokens=100, output_tokens=100, total_tokens=200),
            request_id="offline",
            http_status=200,
        )


root = Path(tempfile.mkdtemp(prefix="combat-product-e2e-"))
os.environ["LOCALAPPDATA"] = str(root / "local-app-data")
if not _diagnostic_log_path().resolve().is_relative_to(root.resolve()):
    raise RuntimeError("Fake API diagnostics are not isolated under its temporary root.")
canon_root = root / "canon-data"
from synthetic_combat_world import build_synthetic_combat_world
packaged_canon_root = data_root()
shutil.copytree(packaged_canon_root, canon_root)
synthetic_canon_root = root / "synthetic-combat-world"
build_synthetic_combat_world(synthetic_canon_root)
synthetic_registry_path = synthetic_canon_root / "characters" / "characters.yaml"
registry_path = canon_root / "characters" / "characters.yaml"
os.environ["ALONG_STREET_DATA_ROOT"] = str(canon_root)

# Keep the finalization browser scenario isolated from repository Canon writes.
registry = yaml.safe_load(registry_path.read_text(encoding="utf-8"))
synthetic_registry = yaml.safe_load(synthetic_registry_path.read_text(encoding="utf-8"))
template = next(character for character in synthetic_registry["characters"] if character["id"] == "test_vanguard")
full_review_fixture = json.loads(json.dumps(
    next(character for character in synthetic_registry["characters"] if character["id"] == "test_striker")
))
full_review_fixture["id"] = "char_combat_review_e2e"
full_review_fixture["name"]["display_name"] = "合成完整技能组角色"
registry["characters"].append(full_review_fixture)
full_acceptance_fixture = json.loads(json.dumps(full_review_fixture))
full_acceptance_fixture["id"] = "char_combat_full_review_e2e"
full_acceptance_fixture["name"]["display_name"] = "合成完整技能组验收角色"
registry["characters"].append(full_acceptance_fixture)
history_review_fixture = json.loads(json.dumps(full_review_fixture))
history_review_fixture["id"] = "char_combat_history_review_e2e"
history_review_fixture["name"]["display_name"] = "合成历史审核隔离角色"
registry["characters"].append(history_review_fixture)
no_draft_fixture = json.loads(json.dumps(full_review_fixture))
no_draft_fixture["id"] = "char_combat_no_draft_e2e"
no_draft_fixture["name"]["display_name"] = "合成无草稿验收角色"
registry["characters"].append(no_draft_fixture)
formalization_fixture = json.loads(json.dumps(template))
formalization_fixture["id"] = "char_combat_finalization_fixture"
formalization_fixture["name"]["display_name"] = "定稿测试角色"
formalization_fixture["combat"].pop("skillkit_v2", None)
registry["characters"].append(formalization_fixture)
mechanic_recovery_character = json.loads(json.dumps(template))
mechanic_recovery_character["id"] = "char_mechanic_recovery_fixture"
mechanic_recovery_character["name"]["display_name"] = "合成历史机制角色"
mechanic_recovery_character["combat"].pop("skillkit_v2", None)
registry["characters"].append(mechanic_recovery_character)
authoring_bridge_character = json.loads(json.dumps(full_review_fixture))
authoring_bridge_character["id"] = "char_legacy_v6_bridge_fixture"
authoring_bridge_character["name"]["display_name"] = "合成历史草稿桥接角色"
registry["characters"].append(authoring_bridge_character)
registry_path.write_text(
    yaml.safe_dump(registry, allow_unicode=True, sort_keys=False),
    encoding="utf-8",
)

adapter = LocalCombatWorldAdapter(root=canon_root)
fake_provider = FakeAuthoringProvider()
source_database = os.environ.get("COMBAT_E2E_SOURCE_DB")
if source_database:
    _backup_database_read_only(Path(source_database), root / "studio.sqlite3")
service, _ = _service(root, fake_provider, adapter=adapter)
# Exercise the real readiness check with the injected Fake Provider resolver.
service.generation_mode = "live"
recovery_record = None
recovery_run_id = None
recovery_prepared = None
recovery_draft = None
authoring_bridge_record = None
authoring_bridge_payload = None
if source_database is None:
    recovery_run_id = "fake_mechanic_recovery_run"
    recovery_prepared = service._prepare_staged_generation({
        "character_id": mechanic_recovery_character["id"],
        "brief": "隔离合成历史草稿；只用于 Fake Provider 机制恢复验收。",
        "scope": ["all"],
    })
    recovery_fixture_path = project_root / "tests" / "fixtures" / "combat" / "mechanic_recovery_historical_draft.json"
    recovery_payload = json.loads(recovery_fixture_path.read_text(encoding="utf-8"))
    recovery_payload["run_id"] = recovery_run_id
    recovery_payload["character_name"] = "合成历史机制角色"
    recovery_payload["creative_brief"] = "隔离合成历史草稿；只用于 Fake Provider 机制恢复验收。"
    recovery_draft = CombatAuthoringDraftV1.model_validate(recovery_payload)
    with PersistenceUnitOfWork(service.database_path) as unit:
        unit.combat_skillkit_generation_runs.create(
            recovery_run_id,
            character_id=mechanic_recovery_character["id"],
            source_fingerprint=recovery_prepared["source_fingerprint"],
            brief=recovery_draft.creative_brief or "",
            character_context=recovery_prepared["character_context"],
            provider="deepseek",
            model="deepseek-flash",
            scope=["all"],
            base_kit=recovery_prepared["current_kit"],
            pipeline_version=4,
        )
        recovery_record = unit.combat_skillkit_drafts.create(
            mechanic_recovery_character["id"],
            recovery_draft.schema_version,
            recovery_prepared["source_fingerprint"],
            recovery_draft.model_dump(mode="json"),
        )
    bridge_brief = "历史角色 E 以既有资源命中敌人，Q 消耗相同资源；保留已确认的 E/Q 行为，补齐 E 冷却与资源获取量。"
    bridge_prepared = service._prepare_staged_generation({
        "character_id": authoring_bridge_character["id"],
        "brief": bridge_brief,
        "scope": ["all"],
    })
    bridge_concept = _concept_v2()
    bridge_draft = CombatAuthoringDraftV1(
        run_id="historical-vnext-bridge-source",
        character_name=authoring_bridge_character["name"]["display_name"],
        creative_brief=bridge_brief,
        combat_identity=bridge_concept.combat_identity.model_dump(mode="json"),
        core_concept=bridge_concept.model_dump(mode="json"),
        skills={
            "basic_attack": AuthoringDraftSkill(
                name="采样连击",
                description="普通攻击积累霜势，为 E/Q 共用的资源循环提供起点。",
                trigger="普通攻击命中时。",
                actions=["命中后获得霜势。"],
            ),
            "passive": AuthoringDraftSkill(
                name="凝霜节拍",
                description="依据当前霜势推进角色的既定节奏。",
                trigger="满足既有资源条件时。",
                actions=["保留历史被动行为。"],
            ),
            "e": AuthoringDraftSkill(
                name="冰棱突击",
                description="E 命中后获得霜势并建立霜线。",
                trigger="主动使用并命中时。",
                actions=["命中后获得霜势；施加霜线。"],
                required_numeric_fields=["skill_e_cooldown_seconds"],
            ),
            "q": AuthoringDraftSkill(
                name="霜华终段",
                description="Q 消耗霜势并兑现霜线。",
                trigger="主动使用并命中时。",
                actions=["消耗霜势；消耗霜线。"],
            ),
            "support": AuthoringDraftSkill(
                name="协同支援",
                description="保留未选技能，不参与本次补全。",
                trigger="轮换支援时。",
                actions=["保留历史支援行为。"],
            ),
        },
        numeric=CombatAuthoringNumericIRV1(values=[AuthoringNumericEntry(
            authoring_id="skill_q_cooldown_seconds",
            target_id="skill_q_cooldown_seconds",
            label="历史 Q 冷却",
            value=Decimal("9"),
            unit="seconds",
        )]),
    )
    authoring_bridge_payload = bridge_draft.model_dump(mode="json")
    with PersistenceUnitOfWork(service.database_path) as unit:
        authoring_bridge_record = unit.combat_skillkit_drafts.create(
            authoring_bridge_character["id"],
            bridge_draft.schema_version,
            bridge_prepared["source_fingerprint"],
            authoring_bridge_payload,
        )
app = create_app(database_path=root / "studio.sqlite3", combat_designer_service=service)


@app.get("/__test__/provider-calls")
def provider_call_count():
    """Expose only the in-memory Fake Provider count to offline browser tests."""

    return {"calls": fake_provider.calls}


@app.get("/__test__/authoring-bridge/fixture")
def authoring_bridge_fixture():
    """Provide an isolated prose-only E/Q Draft with a preserved Q number."""

    if authoring_bridge_record is None or authoring_bridge_payload is None:
        raise HTTPException(status_code=404, detail="Authoring bridge fixture is unavailable.")
    with PersistenceUnitOfWork(service.database_path) as unit:
        current = unit.combat_skillkit_drafts.get(authoring_bridge_record.draft_id)
        if current.payload != authoring_bridge_payload:
            unit.combat_skillkit_drafts.update(
                current.draft_id,
                current.revision,
                payload=authoring_bridge_payload,
                source_fingerprint=current.source_fingerprint,
            )
            unit.commit()
            current = unit.combat_skillkit_drafts.get(current.draft_id)
    return {
        "character_id": authoring_bridge_character["id"],
        "draft_id": current.draft_id,
        "revision": current.revision,
    }


@app.get("/__test__/combat-review/sqlite-evidence")
def combat_review_sqlite_evidence(character_id: str, run_id: str | None = None):
    """Read the isolated SQLite rows used to verify browser persistence."""

    database_path = Path(service.database_path).resolve(strict=True)
    if not database_path.is_relative_to(root.resolve()):
        raise RuntimeError("Combat review evidence must stay under the E2E temp root.")
    connection = sqlite3.connect(f"{database_path.as_uri()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
        run_row = None
        if run_id is not None:
            run_row = connection.execute(
                """
                SELECT run_id, character_id, source_fingerprint, status, revision,
                       base_kit_json, final_kit_json, audit_json
                FROM combat_skillkit_generation_runs WHERE run_id = ?
                """,
                (run_id,),
            ).fetchone()
        draft_rows = connection.execute(
            """
            SELECT draft_id, character_id, schema_version, source_fingerprint,
                   payload_json, review_state, revision
            FROM combat_skillkit_drafts WHERE character_id = ?
            ORDER BY updated_at, draft_id
            """,
            (character_id,),
        ).fetchall()
    finally:
        connection.close()

    run_evidence = None
    if run_row is not None:
        run_evidence = {
            "run_id": run_row["run_id"],
            "character_id": run_row["character_id"],
            "source_fingerprint": run_row["source_fingerprint"],
            "status": run_row["status"],
            "revision": run_row["revision"],
            "base_kit": json.loads(run_row["base_kit_json"]),
            "final_kit": json.loads(run_row["final_kit_json"])
            if run_row["final_kit_json"]
            else None,
            "audit_count": len(json.loads(run_row["audit_json"])),
            "audits": json.loads(run_row["audit_json"]),
        }
    return {
        "storage": "sqlite_file",
        "integrity_check": integrity,
        "run": run_evidence,
        "drafts": [
            {
                "draft_id": row["draft_id"],
                "character_id": row["character_id"],
                "schema_version": row["schema_version"],
                "source_fingerprint": row["source_fingerprint"],
                "payload": json.loads(row["payload_json"]),
                "review_state": row["review_state"],
                "revision": row["revision"],
            }
            for row in draft_rows
        ],
    }


@app.get("/__test__/combat-review/numeric-resolve")
def combat_review_numeric_resolve(draft_id: str):
    """Resolve a saved Draft against the audits linked to that isolated copy."""

    with PersistenceUnitOfWork(service.database_path) as unit:
        record = unit.combat_skillkit_drafts.get(draft_id)
        if record.schema_version != "combat_authoring_draft_v1":
            raise HTTPException(status_code=400, detail="Expected an Authoring Draft.")
        draft = CombatAuthoringDraftV1.model_validate(record.payload)
        audits = _authoring_numeric_audit_history(unit, record)
        catalog = build_authoring_numeric_catalog(draft, audits)
        resolved, errors = catalog.resolve(draft.numeric)
    return {
        "draft_id": record.draft_id,
        "revision": record.revision,
        "c5_target_present": "constellation_c5_layer" in catalog.targets,
        "c5_saved_value": next((
            item.model_dump(mode="json")
            for item in resolved.values
            if item.authoring_id == "c5_q_per_stack_extra"
        ), None),
        "c5_errors": [
            item for item in errors
            if item.get("authoring_id") == "c5_q_per_stack_extra"
        ],
    }


@app.get("/__test__/combat-review/finalization-issues")
def combat_review_finalization_issues(draft_id: str):
    """Run the strict finalization validator without writing or checking Canon identity."""

    with PersistenceUnitOfWork(service.database_path) as unit:
        record = unit.combat_skillkit_drafts.get(draft_id)
        if record.schema_version != "combat_authoring_draft_v1":
            raise HTTPException(status_code=400, detail="Expected an Authoring Draft.")
        draft = CombatAuthoringDraftV1.model_validate(record.payload)
        audits = _authoring_numeric_audit_history(unit, record)
        catalog = build_authoring_numeric_catalog(draft, audits)
        issues = _authoring_finalization_issues(draft, reference_catalog=catalog)
    return {"draft_id": draft_id, "revision": record.revision, "issues": issues}


if recovery_record is not None:
    def _reset_mechanic_recovery_fixture() -> None:
        """Restore the shared synthetic draft before each sequential browser case."""

        with PersistenceUnitOfWork(service.database_path) as unit:
            run = unit.combat_skillkit_generation_runs.get(recovery_run_id)
            unit.combat_skillkit_generation_runs.update(
                recovery_run_id,
                expected_revision=run.revision,
                # This fixture is a saved historical work item, not an active
                # generation. Keeping it QUEUED would suppress the author's
                # next action after a reload.
                status="CANCELLED",
                current_stage="core_concept",
                stage_status={
                    "core_concept": "CANCELLED",
                    "skill_mechanics": "NOT_STARTED",
                    "numeric_constellations": "NOT_STARTED",
                    "compile": "NOT_STARTED",
                    "mechanism_validation": "NOT_STARTED",
                    "human_review": "NOT_STARTED",
                },
                core_proposal=None,
                skill_proposal={
                    "schema_version": COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
                    "skills": {
                        "basic_attack": {
                            "status": "DEFINED",
                            "name": "历史 Stage B 普通攻击",
                            "description": "普通攻击命中后获取采样资源。",
                            "input_type": "direct_action",
                            "trigger": "普通攻击命中时。",
                            "role_in_loop": "build",
                            "actions": [{
                                "kind": "resource_gain",
                                "timing_intent": "direct_hit",
                                "trigger_text": "普通攻击命中后获取采样",
                                "target": "self",
                                "detail": "",
                                "resource": {"namespace": "resource", "id": "sample_stack"},
                            }],
                            "modes": [],
                            "numeric_fields": ["action_time_seconds"],
                        },
                    },
                    "states": [],
                },
                numeric_proposal=None,
                final_kit=None,
                error=None,
                audits=[],
                cancel_requested=False,
                resume_count=0,
            )
            record = unit.combat_skillkit_drafts.get(recovery_record.draft_id)
            unit.combat_skillkit_drafts.update(
                record.draft_id,
                record.revision,
                payload=recovery_draft.model_dump(mode="json"),
                source_fingerprint=recovery_prepared["source_fingerprint"],
            )
        fake_provider.fail_next_call = False
        fake_provider.partial = False
        fake_provider.numeric_partial = False
        fake_provider.repair_acceptance = False
        fake_provider.repair_sequence_attempts = 0


    @app.get("/__test__/mechanic-recovery/fixture")
    def mechanic_recovery_fixture():
        _reset_mechanic_recovery_fixture()
        return {
            "character_id": mechanic_recovery_character["id"],
            "run_id": recovery_run_id,
            "draft_id": recovery_record.draft_id,
        }

    @app.get("/__test__/mechanic-recovery/evidence-fixture")
    def mechanic_evidence_fixture():
        """A pre-Typed historical slot whose prose still exactly matches its Run."""
        from character_intelligence.combat_skillkit_creative_ir import (
            SkillMechanicIntentIRV1, compile_skill_mechanic_intent,
            concept_ir_from_payload, extract_authoring_draft,
        )
        _reset_mechanic_recovery_fixture()
        with PersistenceUnitOfWork(service.database_path) as unit:
            record = unit.combat_skillkit_drafts.get(recovery_record.draft_id)
            draft = CombatAuthoringDraftV1.model_validate(record.payload)
            run = unit.combat_skillkit_generation_runs.get(recovery_run_id)
            concept = concept_ir_from_payload(draft.core_concept)
            mechanic, _ = compile_skill_mechanic_intent(
                SkillMechanicIntentIRV1.model_validate(run.skill_proposal["skills"]["basic_attack"]),
                slot="basic_attack", resource_ids={r.resource_id for r in concept.resources},
                existing_states=list(draft.typed_states or []),
            )
            draft.skills["basic_attack"] = extract_authoring_draft(
                {"skills": {"basic_attack": mechanic.model_dump(mode="json")}}, run.run_id,
            ).skills["basic_attack"]
            unit.combat_skillkit_drafts.update(record.draft_id, record.revision,
                payload=draft.model_dump(mode="json"), source_fingerprint=record.source_fingerprint)
        return {"character_id": mechanic_recovery_character["id"], "run_id": recovery_run_id,
                "draft_id": recovery_record.draft_id}


@app.get("/__test__/mechanic-recovery/provider-calls")
def mechanic_recovery_provider_calls():
    return {"calls": fake_provider.calls}


@app.post("/__test__/mechanic-recovery/fail-next-provider-call")
def mechanic_recovery_fail_next_provider_call():
    fake_provider.fail_next_call = True
    return {"armed": True}

if __name__ == "__main__":
    import uvicorn

    try:
        uvicorn.run(app, host="127.0.0.1", port=18501, log_level="warning")
    finally:
        resolved_root = root.resolve()
        temporary_root = Path(tempfile.gettempdir()).resolve()
        if resolved_root.parent != temporary_root or not resolved_root.name.startswith("combat-product-e2e-"):
            raise RuntimeError("Refusing to remove Fake API data outside its task-owned temporary root.")
        shutil.rmtree(resolved_root)
