"""Side-effect-free planning and merge logic for V6 candidate review.

The web service owns Run and Draft loading, revision/CAS, audit writes, and
persistence. This module validates explicit acceptance scope and builds the
Draft value that the service may persist after review succeeds.
"""

from __future__ import annotations

import copy
import re
from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from typing import Any

from pydantic import ValidationError

from character_intelligence.combat_mechanic_decisions import (
    decision_resolution_status,
    decision_target_resolution,
    reconcile_applied_decisions,
)
from character_intelligence.combat_numeric_references import (
    NumericReferenceCatalog,
    build_authoring_numeric_catalog,
)
from character_intelligence.combat_skillkit_creative_ir import (
    AuthoringConstellation,
    AuthoringNumericEntry,
    CombatAuthoringDraftV1,
    CombatAuthoringNumericIRV1,
    CombatSkillKitMechanicIRV2,
    CreativeIRValidationError,
    authoring_states_binding_fingerprint,
    concept_ir_from_payload,
    constellation_mechanic_binding_fingerprint,
    constellation_mechanic_status,
)
from character_intelligence.combat_skillkit_v2 import ALL_SKILL_SLOTS

from .combat_generation_request import _content_sha256, _request_error
from .combat_skill_references import typed_skill_references


def decision_numeric_issue_context(
    draft: CombatAuthoringDraftV1,
    audits: list[Any] | None,
    issue: Mapping[str, Any],
    *,
    parameter_label: str | None = None,
) -> dict[str, Any] | None:
    """Build source-bound decision metadata for a numeric diagnostic when known."""
    target_id = issue.get("target_id")
    if not isinstance(target_id, str):
        return None
    source_path = issue.get("source_path")
    source_path = source_path if isinstance(source_path, str) else None
    resolution = decision_target_resolution(draft, audits, target_id)
    constellation_source = re.match(r"^numeric\.constellations\.(C[1-6])(?:\.|$)", source_path or "")
    if resolution.get("decision_id") is None and not constellation_source:
        return None
    rule = resolution.get("rule")
    rule = rule if isinstance(rule, Mapping) else {}
    constellation_id = rule.get("constellation_id")
    if not isinstance(constellation_id, str) and constellation_source:
        constellation_id = constellation_source.group(1)
    skill_slot = rule.get("skill_slot")
    return {
        "decision_id": resolution.get("decision_id"),
        "decision_status": resolution.get("status"),
        "decision_skill_slot": skill_slot if isinstance(skill_slot, str) else None,
        "decision_constellation_id": constellation_id if isinstance(constellation_id, str) else None,
        "message": _decision_target_resolution_message(
            draft,
            audits,
            target_id,
            parameter_label=parameter_label,
            source_path=source_path,
            decision_context=resolution,
        ),
    }

def _decision_target_resolution_message(
    draft: CombatAuthoringDraftV1,
    audits: list[Any] | None,
    target_id: str,
    *,
    parameter_label: str | None = None,
    source_path: str | None = None,
    decision_context: Mapping[str, Any] | None = None,
) -> str:
    """Explain decision-backed target loss using the saved rule's own context."""
    context = dict(decision_context or decision_target_resolution(draft, audits, target_id))
    reason = str(context.get("status") or decision_resolution_status(draft, audits, target_id))
    rule = context.get("rule")
    rule = rule if isinstance(rule, Mapping) else {}
    constellation_id = rule.get("constellation_id")
    if not isinstance(constellation_id, str) and source_path:
        match = re.match(r"^numeric\.constellations\.(C[1-6])(?:\.|$)", source_path)
        constellation_id = match.group(1) if match else None
    skill_slot = rule.get("skill_slot")
    scope = (
        f"{constellation_id} 命座"
        if isinstance(constellation_id, str)
        else f"{skill_slot} 技能"
        if isinstance(skill_slot, str)
        else "关联机制"
    )
    value_label = parameter_label or "已保存数值"
    decision_id = context.get("decision_id")
    decision_label = f"机制决定 {decision_id}" if isinstance(decision_id, str) else "已批准机制决定证据"
    reason_text = {
        "MISSING_DECISION": "没有找到可验证的已批准机制决定。",
        "REJECTED": f"{decision_label}已被拒绝。",
        "SUPERSEDED": f"{decision_label}已因来源机制被替代而失效。",
        "NOT_APPROVED": f"{decision_label}尚未批准。",
        "TARGET_RULE_MISSING": f"{decision_label}没有关联到这个数值目标。",
        "SOURCE_MISSING": f"{decision_label}引用的来源字段不存在或无法读取。",
        "SOURCE_MISMATCH": f"{decision_label}的来源指纹与当前机制文本不一致。",
        "SOURCE_MATCHES_TARGET_UNAVAILABLE": f"{decision_label}的来源仍匹配，但 Numeric Target 目录没有生成对应目标。",
        "INVALID_DECISION": f"{decision_label}的审核记录格式无效。",
    }.get(reason, f"{decision_label}当前无法证明仍适用于此目标。")
    action = (
        f"请查看{scope}效果和对应历史审核记录；原数值保持不变，不会自动删除或重绑。"
        "来源无法验证时，需要人工重新审核机制决定。"
    )
    return f"{scope}的「{value_label}」无法关联到可用机制决定：{reason_text}{action}"

def candidate_action_references(
    mechanics: CombatSkillKitMechanicIRV2,
) -> dict[tuple[str, str], set[str]]:
    references: dict[tuple[str, str], set[str]] = {}
    for slot, skill in mechanics.skills.items():
        actions = [*skill.actions, *(action for mode in skill.modes for action in mode.actions)]
        for action in actions:
            reference_id = getattr(action, "reference_id", None)
            if not isinstance(reference_id, str):
                continue
            if action.kind in {"resource_gain", "resource_spend"}:
                references.setdefault(("resource", reference_id), set()).add(slot)
            elif action.kind in {"state_apply", "state_consume", "state_clear"}:
                references.setdefault(("state", reference_id), set()).add(slot)
    return references

def _numeric_issue_identity(issue: Mapping[str, Any]) -> str:
    """Identify the complete numeric diagnostic, including source and scope."""
    return _content_sha256(dict(issue))

def _numeric_issue_is_selected(
    issue: Mapping[str, Any],
    *,
    selection: Mapping[str, Any],
    current: CombatAuthoringDraftV1 | None,
    merged: CombatAuthoringDraftV1,
    context: Mapping[str, Any],
    catalogs: list[NumericReferenceCatalog],
) -> bool:
    selected_numeric = set(selection["numeric_target_ids"])
    selected_constellations = set(selection["constellation_ids"])
    selected_slots = set(selection["skill_slots"])
    target_ids = {
        item for item in (issue.get("target_id"),)
        if isinstance(item, str) and item
    }
    authoring_id = issue.get("authoring_id")
    for draft in (current, merged):
        if draft is None or draft.numeric is None:
            continue
        target_ids.update(
            entry.target_id
            for entry in draft.numeric.values
            if entry.authoring_id == authoring_id and entry.target_id
        )
    initial_entry = context["initial_by_id"].get(issue.get("target_id"))
    if initial_entry is not None and initial_entry.authoring_id == authoring_id:
        target_ids.add(issue["target_id"])
    if target_ids & selected_numeric:
        return True

    paths = [issue.get("field_path"), issue.get("source_path")]
    paths.extend(
        target.get("field_path")
        for catalog in catalogs
        for target_id, target in catalog.targets.items()
        if target_id in target_ids and isinstance(target.get("field_path"), str)
    )
    paths.extend(
        target.field_path
        for target_id, target in context["targets"].items()
        if target_id in target_ids
    )

    constellation_ids = set()
    for path in paths:
        if not isinstance(path, str):
            continue
        indexed_constellation = re.search(r"numeric\.constellations\[(\d+)\]", path)
        named_constellation = re.search(r"constellations\.(C[1-6])(?:\.|$)", path)
        if indexed_constellation:
            index = int(indexed_constellation.group(1))
            if 0 <= index < 6:
                constellation_ids.add(f"C{index + 1}")
        elif named_constellation:
            constellation_ids.add(named_constellation.group(1))
        slot_match = re.match(r"skills\.([a-z_]+)(?:\.|$)", path)
        if slot_match and slot_match.group(1) in ALL_SKILL_SLOTS:
            if slot_match.group(1) in selected_slots:
                return True

    for value in (authoring_id, *target_ids):
        if isinstance(value, str):
            match = re.match(r"^c([1-6])_", value)
            if match:
                constellation_ids.add(f"C{match.group(1)}")
            match = re.match(r"^constellation_c([1-6])_", value)
            if match:
                constellation_ids.add(f"C{match.group(1)}")
    if constellation_ids & selected_constellations:
        return True

    candidate_references = candidate_action_references(context["candidate_mechanics"])
    current_references: dict[tuple[str, str], set[str]] = {}
    if current is not None:
        for slot, skill in current.skills.items():
            for reference in typed_skill_references(skill):
                current_references.setdefault(reference, set()).add(slot)
    for path in paths:
        if not isinstance(path, str):
            continue
        parts = path.split(".")
        if len(parts) < 2 or parts[0] not in {"resources", "states"}:
            continue
        kind = "resource" if parts[0] == "resources" else "state"
        owners = candidate_references.get((kind, parts[1]), set())
        owners = owners | current_references.get((kind, parts[1]), set())
        if owners & selected_slots:
            return True
    return False

def _validate_partial_numeric_merge(
    current: CombatAuthoringDraftV1 | None,
    merged: CombatAuthoringDraftV1,
    *,
    run: Any,
    context: Mapping[str, Any],
    selection: Mapping[str, Any],
) -> tuple[CombatAuthoringNumericIRV1 | None, list[dict[str, Any]], list[dict[str, Any]]]:
    """Block new or selected numeric errors while exposing unrelated old ones."""
    if merged.numeric is None:
        return None, [], []

    audits = list(context.get("numeric_audits", run.audits))
    merged_catalog = build_authoring_numeric_catalog(merged, audits)
    resolved, merged_errors = merged_catalog.resolve(merged.numeric)
    if selection["mode"] == "FULL" and not merged_errors:
        # Standard growth is implicit during generation. Only expand omitted levels:
        # an explicit provider curve may have different intermediate levels.
        implicit = [entry for entry in resolved.values if not entry.level_values]
        expanded = merged_catalog.expand(
            resolved.model_copy(update={"values": implicit}), merged.standard_growth_curve,
        )
        by_id = {entry.authoring_id: entry for entry in expanded.values}
        resolved = resolved.model_copy(update={
            "values": [by_id.get(entry.authoring_id, entry) for entry in resolved.values],
        })
    if current is None or current.numeric is None:
        baseline_errors: list[dict[str, Any]] = []
        baseline_catalog = build_authoring_numeric_catalog(current or merged, audits)
    else:
        baseline_catalog = build_authoring_numeric_catalog(current, audits)
        _, baseline_errors = baseline_catalog.resolve(current.numeric)
    baseline_by_identity = {
        _numeric_issue_identity(issue): issue
        for issue in baseline_errors
    }

    blockers: list[dict[str, Any]] = []
    known_issues: list[dict[str, Any]] = []
    baseline_values = {
        item.authoring_id: item
        for item in (current.numeric.values if current is not None and current.numeric is not None else [])
    }
    merged_values = {item.authoring_id: item for item in merged.numeric.values}
    resolved_values = {item.authoring_id: item for item in resolved.values}
    known_authoring_ids: set[str] = set()

    for issue in merged_errors:
        is_existing = _numeric_issue_identity(issue) in baseline_by_identity
        is_affected = _numeric_issue_is_selected(
            issue,
            selection=selection,
            current=current,
            merged=merged,
            context=context,
            catalogs=[baseline_catalog, merged_catalog],
        )
        authoring_id = issue.get("authoring_id")
        saved = baseline_values.get(authoring_id) if isinstance(authoring_id, str) else None
        decision_context = decision_numeric_issue_context(
            merged,
            audits,
            issue,
            parameter_label=saved.label if saved is not None else None,
        )
        decision_source_changed = bool(decision_context and decision_context.get("decision_status") in {
            "SOURCE_MISSING",
            "SOURCE_MISMATCH",
        })
        if selection["mode"] == "PARTIAL" and is_existing and not is_affected and not decision_source_changed:
            if isinstance(authoring_id, str):
                known_authoring_ids.add(authoring_id)
            known_issues.append({
                "issue_id": _numeric_issue_identity(issue),
                "authoring_id": authoring_id,
                "parameter_label": saved.label if saved is not None else None,
                "target_id": issue.get("target_id"),
                "field_path": issue.get("field_path"),
                "source_path": issue.get("source_path"),
                "unit": issue.get("unit"),
                "rule_code": issue.get("rule_code"),
                "message": decision_context.get("message") if decision_context else issue.get("message"),
            })
            continue
        blockers.append({
            "code": issue.get("rule_code", "V6_NUMERIC_TARGET_INVALID"),
            "message": decision_context.get("message") if decision_context else issue.get("message", "数值目标不能绑定到当前技能机制。"),
            "target_id": issue.get("target_id"),
            "field_path": issue.get("field_path"),
            "source_path": issue.get("source_path"),
            "authoring_id": issue.get("authoring_id"),
            "unit": issue.get("unit"),
        })

    for authoring_id in known_authoring_ids:
        if merged_values.get(authoring_id) == baseline_values.get(authoring_id):
            resolved_values[authoring_id] = baseline_values[authoring_id]
    resolved = resolved.model_copy(update={"values": list(resolved_values.values())})
    return resolved, blockers, known_issues

def plan_v6_candidate_selection(
    run: Any,
    candidate: CombatAuthoringDraftV1,
    context: Mapping[str, Any],
    raw_selection: Mapping[str, Any],
    expected_draft_revision: Any,
) -> dict[str, Any]:
    mode = raw_selection.get("mode")
    if mode not in {"FULL", "PARTIAL"}:
        raise _request_error("selection.mode 必须是 FULL 或 PARTIAL。")

    def selected_strings(key: str, allowed: set[str]) -> list[str]:
        value = raw_selection.get(key, [])
        if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
            raise _request_error(f"selection.{key} 必须是字符串列表。")
        if len(value) != len(set(value)) or set(value) - allowed:
            raise _request_error(f"selection.{key} 包含重复或不支持的目标。")
        return list(value)

    slots = selected_strings("skill_slots", set(ALL_SKILL_SLOTS))
    constellation_ids = selected_strings(
        "constellation_ids", {f"C{index}" for index in range(1, 7)}
    )
    numeric_target_ids = selected_strings("numeric_target_ids", set(context["targets"]))
    default_source = raw_selection.get("numeric_source_default")
    if default_source not in {"INITIAL", "CALIBRATED"}:
        raise _request_error("selection.numeric_source_default 必须明确选择 INITIAL 或 CALIBRATED。")
    overrides = raw_selection.get("numeric_source_overrides", {})
    if not isinstance(overrides, Mapping):
        raise _request_error("selection.numeric_source_overrides 必须是目标 ID 到来源的映射。")
    if any(
        not isinstance(key, str)
        or key not in context["targets"]
        or value not in {"INITIAL", "CALIBRATED"}
        for key, value in overrides.items()
    ):
        raise _request_error("数值来源覆盖包含未知目标或无效来源。")
    numeric_value_overrides = raw_selection.get("numeric_value_overrides", {})
    if not isinstance(numeric_value_overrides, Mapping):
        raise _request_error("selection.numeric_value_overrides 必须是目标 ID 到数值字符串的映射。")
    if any(
        not isinstance(key, str)
        or key not in context["targets"]
        or not isinstance(value, (str, int, float, Decimal))
        or isinstance(value, bool)
        for key, value in numeric_value_overrides.items()
    ):
        raise _request_error("数值编辑包含未知目标或无效数值。")

    include_core = raw_selection.get("include_core_concept", False)
    include_states = raw_selection.get("include_states", False)
    if not isinstance(include_core, bool) or not isinstance(include_states, bool):
        raise _request_error("include_core_concept 和 include_states 必须是布尔值。")

    if mode == "FULL":
        slots = list(ALL_SKILL_SLOTS)
        constellation_ids = [f"C{index}" for index in range(1, 7)]
        numeric_target_ids = list(context["targets"])
        include_core = True
        include_states = True
    elif not any((slots, constellation_ids, numeric_target_ids, include_core, include_states)):
        raise _request_error("局部采纳至少要选择一个技能、命座、数值或机制区段。")

    selected_ids = set(numeric_target_ids)
    source_map = {
        target_id: overrides.get(target_id, default_source)
        for target_id in numeric_target_ids
    }
    unused_overrides = set(overrides) - selected_ids
    if unused_overrides:
        raise _request_error("数值来源覆盖只能用于本次选中的目标。")
    unused_value_overrides = set(numeric_value_overrides) - selected_ids
    if unused_value_overrides:
        raise _request_error("数值编辑只能用于本次选中的 Numeric Target。")

    blockers: list[dict[str, Any]] = []
    dependencies: list[dict[str, Any]] = []
    draft_record = context.get("draft_record")
    authorized_revision = context.get("authorized_revision")
    stale = False
    if draft_record is not None:
        if draft_record.revision != authorized_revision:
            stale = True
        if isinstance(expected_draft_revision, bool) or not isinstance(expected_draft_revision, int):
            stale = True
        elif expected_draft_revision != draft_record.revision:
            stale = True
    elif context.get("target_draft_id") is not None:
        stale = True
    elif context.get("existing_draft_ids"):
        blockers.append({
            "code": "V6_SOURCE_DRAFT_REQUIRED",
            "message": "当前角色已有 Authoring Draft，但本次 Run 未绑定该作品；请从明确选择的 Draft 重新生成，不能猜测目标作品。",
            "existing_draft_ids": context["existing_draft_ids"],
        })
    elif expected_draft_revision is not None:
        stale = True

    if stale:
        blockers.insert(0, {
            "code": "V6_CANDIDATE_STALE",
            "message": "候选来源修订与当前 Draft 不一致；候选和 Run 审计仍保留，本次没有覆盖当前作品。",
            "required_slots": [],
        })

    selected_slot_set = set(slots)
    references = candidate_action_references(context["candidate_mechanics"])
    bridge = context.get("authoring_bridge")
    if isinstance(bridge, Mapping):
        allowed_slots = set(bridge.get("allowed_skill_slots", []))
        allowed_numeric_ids = set(bridge.get("allowed_numeric_target_ids", []))
        preserved_numeric_ids = set(bridge.get("preserved_numeric_target_ids", []))
        if mode != "PARTIAL":
            blockers.append({
                "code": "V6_AUTHORING_BRIDGE_REQUIRES_PARTIAL_ACCEPTANCE",
                "message": "历史草稿补全只能按明确选择的技能范围采纳，不能应用完整技能组。",
                "required_slots": sorted(allowed_slots),
            })
        out_of_scope_slots = selected_slot_set - allowed_slots
        if out_of_scope_slots:
            blockers.append({
                "code": "V6_AUTHORING_BRIDGE_SCOPE_EXCEEDED",
                "message": f"本次历史补全未授权修改技能：{', '.join(sorted(out_of_scope_slots))}。",
                "required_slots": sorted(allowed_slots),
            })
        out_of_scope_targets = set(numeric_target_ids) - allowed_numeric_ids
        if out_of_scope_targets:
            blockers.append({
                "code": "V6_AUTHORING_BRIDGE_NUMERIC_SCOPE_EXCEEDED",
                "message": (
                    "所选数值包含当前 Draft 已有值或授权范围外目标；历史已确认数值不会被覆盖。"
                ),
                "required_fields": sorted(out_of_scope_targets),
                "required_slots": sorted(allowed_slots),
            })
        preserved_overrides = set(numeric_value_overrides) & preserved_numeric_ids
        if preserved_overrides:
            blockers.append({
                "code": "V6_AUTHORING_BRIDGE_PRESERVE_EXISTING_NUMERIC",
                "message": "当前 Draft 已有的数值不可由历史补全候选覆盖。",
                "required_fields": sorted(preserved_overrides),
            })
        if constellation_ids:
            blockers.append({
                "code": "V6_AUTHORING_BRIDGE_CONSTELLATIONS_OUT_OF_SCOPE",
                "message": "历史技能补全不包含 C1–C6；命座候选保持在 Run 中，不会写入 Draft。",
            })
        if include_core:
            blockers.append({
                "code": "V6_AUTHORING_BRIDGE_CORE_OUT_OF_SCOPE",
                "message": "历史技能补全不会替换角色核心概念或资源目录。当前机制依赖新资源定义时，必须另行设计后再审核。",
            })
        candidate_states_by_id = {
            item.state_id: item.model_dump(mode="json")
            for item in context["candidate_mechanics"].states
        }
        current_states_by_id: dict[str, dict[str, Any]] = {}
        current_has_unverified_states = False
        if draft_record is not None:
            try:
                current_for_bridge = CombatAuthoringDraftV1.model_validate(draft_record.payload)
            except ValidationError:
                current_has_unverified_states = True
            else:
                states_are_bound = (
                    current_for_bridge.typed_states is not None
                    and authoring_states_binding_fingerprint(current_for_bridge)
                    == current_for_bridge.typed_states_binding_fingerprint
                )
                if states_are_bound:
                    current_states_by_id = {
                        item.state_id: item.model_dump(mode="json")
                        for item in current_for_bridge.typed_states or []
                    }
                elif current_for_bridge.states:
                    current_has_unverified_states = True
        if include_states and current_has_unverified_states:
            blockers.append({
                "code": "V6_AUTHORING_BRIDGE_CURRENT_STATES_UNVERIFIED",
                "message": "当前 Draft 含未绑定的历史状态文本；无法安全替换状态目录。请先恢复状态来源。",
            })
        for state_id, candidate_state in candidate_states_by_id.items():
            if current_states_by_id.get(state_id) == candidate_state:
                continue
            owners = references.get(("state", state_id), set())
            if owners - selected_slot_set:
                blockers.append({
                    "code": "V6_AUTHORING_BRIDGE_STATE_SCOPE_DEPENDENCY",
                    "message": f"新状态 {state_id} 同时服务于未选择的技能 {', '.join(sorted(owners - selected_slot_set))}。",
                    "reference_id": state_id,
                    "required_slots": sorted(owners),
                })
    for (reference_kind, reference_id), owners in references.items():
        selected_owners = owners & selected_slot_set
        if not selected_owners:
            continue
        required_slots = sorted(owners)
        missing_slots = sorted(owners - selected_slot_set)
        dependency = {
            "kind": reference_kind,
            "reference_id": reference_id,
            "selected_slots": sorted(selected_owners),
            "required_slots": required_slots,
        }
        dependencies.append(dependency)
        if missing_slots:
            blockers.append({
                "code": "V6_SHARED_MECHANIC_DEPENDENCY",
                "message": f"{reference_kind} {reference_id} 同时被 {', '.join(required_slots)} 使用；不能只替换其中一项。",
                "reference_id": reference_id,
                "required_slots": required_slots,
            })

    current = (
        CombatAuthoringDraftV1.model_validate(draft_record.payload)
        if draft_record is not None else None
    )
    if current is not None:
        current_resource_by_id: dict[str, dict[str, Any]] = {}
        try:
            if current.core_concept:
                current_resource_by_id = {
                    item.resource_id: item.model_dump(mode="json")
                    for item in concept_ir_from_payload(current.core_concept).resources
                }
        except (CreativeIRValidationError, ValidationError, TypeError, ValueError):
            current_resource_by_id = {}
        candidate_resource_by_id = {
            item.resource_id: item.model_dump(mode="json")
            for item in context["candidate_concept"].resources
        }
        selected_resource_ids = {
            reference_id for (kind, reference_id), owners in references.items()
            if kind == "resource" and owners & selected_slot_set
        }
        for reference_id in sorted(selected_resource_ids):
            current_resource = current_resource_by_id.get(reference_id)
            candidate_resource = candidate_resource_by_id.get(reference_id)
            if candidate_resource is None:
                blockers.append({
                    "code": "V6_RESOURCE_DEFINITION_MISSING",
                    "message": f"候选没有为所选技能引用的资源 {reference_id} 提供定义。",
                    "reference_id": reference_id,
                    "required_fields": ["core_concept"],
                    "required_slots": [],
                })
            elif current_resource != candidate_resource and not include_core:
                blockers.append({
                    "code": "V6_CORE_RESOURCE_NOT_SELECTED",
                    "message": f"所选技能引用的资源 {reference_id} 与当前 Draft 定义不同；需要明确接受 Stage A 资源定义。",
                    "reference_id": reference_id,
                    "required_fields": ["core_concept"],
                    "required_slots": [],
                })

        current_state_by_id = {
            item.state_id: item.model_dump(mode="json")
            for item in current.typed_states or []
        } if (
            current.typed_states is not None
            and authoring_states_binding_fingerprint(current) == current.typed_states_binding_fingerprint
        ) else {}
        selected_state_ids = {
            reference_id for (kind, reference_id), owners in references.items()
            if kind == "state" and owners & selected_slot_set
        }
        candidate_state_by_id = {
            item.state_id: item.model_dump(mode="json")
            for item in context["candidate_mechanics"].states
        }
        if (
            mode != "FULL"
            and (selected_slot_set or include_states)
            and current.approved_mechanic_decisions
        ):
            decided_state_ids: set[str] = set()
            has_unscoped_decision = False
            for decision in current.approved_mechanic_decisions.values():
                state_id = decision.get("state_id") if isinstance(decision, Mapping) else None
                if isinstance(state_id, str) and state_id:
                    decided_state_ids.add(state_id)
                else:
                    has_unscoped_decision = True
            changed_decided_states = sorted(
                state_id
                for state_id in decided_state_ids
                if include_states
                and current_state_by_id.get(state_id) != candidate_state_by_id.get(state_id)
            )
            if has_unscoped_decision or changed_decided_states:
                impact = (
                    f"涉及已确认来源状态：{', '.join(changed_decided_states)}。"
                    if changed_decided_states
                    else "当前审核决定没有可核对的技能或状态来源。"
                )
                required_decision_fields = [
                    f"states.{state_id}" for state_id in changed_decided_states
                ]
                if has_unscoped_decision:
                    required_decision_fields.append("approved_mechanic_decisions")
                blockers.append({
                    "code": "V6_EXISTING_MECHANIC_DECISIONS_REQUIRE_REVIEW",
                    "message": (
                        f"{impact}局部采纳无法证明这些决定仍适用；请先复核相关来源，再重新检查候选。"
                    ),
                    "required_fields": required_decision_fields,
                    "required_slots": sorted(selected_slot_set),
                })
        for reference_id in sorted(selected_state_ids):
            current_state = current_state_by_id.get(reference_id)
            candidate_state = candidate_state_by_id.get(reference_id)
            if candidate_state is None:
                blockers.append({
                    "code": "V6_STATE_DEFINITION_MISSING",
                    "message": f"候选没有为所选技能引用的状态 {reference_id} 提供定义。",
                    "reference_id": reference_id,
                    "required_fields": ["states"],
                    "required_slots": [],
                })
            elif current_state != candidate_state and not include_states:
                blockers.append({
                    "code": "V6_STATE_DEFINITION_NOT_SELECTED",
                    "message": f"所选技能引用的状态 {reference_id} 与当前 Draft 定义不同；需要明确接受候选 Typed State 定义。",
                    "reference_id": reference_id,
                    "required_fields": ["states"],
                    "required_slots": [],
                })

        if include_core:
            changed_resources = {
                resource_id
                for resource_id in set(current_resource_by_id) | set(candidate_resource_by_id)
                if current_resource_by_id.get(resource_id) != candidate_resource_by_id.get(resource_id)
            }
            for reference_id in sorted(changed_resources):
                for slot, skill in current.skills.items():
                    if slot in selected_slot_set or skill.typed_mechanic is None:
                        continue
                    if ("resource", reference_id) in typed_skill_references(skill):
                        blockers.append({
                            "code": "V6_UNSELECTED_SKILL_USES_CHANGED_RESOURCE",
                            "message": f"保留中的 {slot} 技能仍引用将被更改的资源 {reference_id}。",
                            "reference_id": reference_id,
                            "required_slots": [slot, *sorted(selected_slot_set)],
                        })

        if include_states:
            changed_states = {
                state_id
                for state_id in set(current_state_by_id) | set(candidate_state_by_id)
                if current_state_by_id.get(state_id) != candidate_state_by_id.get(state_id)
            }
            for reference_id in sorted(changed_states):
                for slot, skill in current.skills.items():
                    if slot in selected_slot_set:
                        continue
                    if ("state", reference_id) in typed_skill_references(skill):
                        blockers.append({
                            "code": "V6_UNSELECTED_SKILL_USES_CHANGED_STATE",
                            "message": f"保留中的 {slot} 技能仍引用将被更改的状态 {reference_id}。",
                            "reference_id": reference_id,
                            "required_slots": [slot, *sorted(selected_slot_set)],
                        })

    initial_by_id: Mapping[str, Any] = context["initial_by_id"]
    calibrated_by_id: Mapping[str, Any] = context["calibrated_by_id"]
    calibration_changes = {
        item.target_id: item
        for item in (context["calibrated_numeric"].design_basis.calibration_changes
                     if context["calibrated_numeric"] is not None else [])
    }
    selected_numeric_values: list[dict[str, Any]] = []
    for target_id in numeric_target_ids:
        initial_entry = initial_by_id[target_id]
        selected_source = source_map[target_id]
        entry = initial_entry
        if selected_source == "CALIBRATED":
            calibrated_entry = calibrated_by_id.get(target_id)
            if calibrated_entry is None:
                blockers.append({
                    "code": "V6_CALIBRATION_UNAVAILABLE",
                    "message": f"数值目标 {target_id} 没有可验证的 Stage C 校准值。",
                    "target_id": target_id,
                })
            else:
                entry = calibrated_entry
                if calibrated_entry.value != initial_entry.value:
                    target = context["targets"][target_id]
                    change = calibration_changes.get(target_id)
                    if (
                        target.calibration_role != "BALANCE"
                        or change is None
                        or change.before != initial_entry.value
                        or change.after != calibrated_entry.value
                        or not change.reason.strip()
                    ):
                        blockers.append({
                            "code": "V6_CALIBRATION_CHANGE_NOT_VERIFIED",
                            "message": f"目标 {target_id} 的 Stage C 变化缺少有效的平衡校准证据；机制决定型数值不能通过校准应用。",
                            "target_id": target_id,
                        })
        if target_id in numeric_value_overrides:
            raw_value = numeric_value_overrides[target_id]
            try:
                edited_value = Decimal(str(raw_value))
            except (InvalidOperation, ValueError):
                raise _request_error(f"Numeric Target {target_id} 的编辑值不是有效数值。") from None
            if not edited_value.is_finite() or edited_value < 0:
                raise _request_error(f"Numeric Target {target_id} 必须是有限且非负的数值。")
            if context["targets"][target_id].unit == "charges" and edited_value != edited_value.to_integral_value():
                raise _request_error(f"Numeric Target {target_id} 使用 charges 单位，必须为整数。")
            try:
                entry = AuthoringNumericEntry.model_validate({
                    **entry.model_dump(mode="python"),
                    "value": edited_value,
                })
            except ValidationError:
                raise _request_error(
                    f"Numeric Target {target_id} 超出当前数值 Schema 的精度或范围；草稿未修改。"
                ) from None
        selected_numeric_values.append(entry.model_copy(update={
            "target_fingerprint": (
                entry.target_fingerprint
                if target_id in context.get("draft_target_ids", set())
                else None
            ),
        }).model_dump(mode="json"))

    initial_constellations = {
        item.id: item for item in context["initial_numeric"].constellations
    }
    if set(initial_constellations) != {f"C{index}" for index in range(1, 7)}:
        blockers.append({
            "code": "V6_CONSTELLATION_SET_INCOMPLETE",
            "message": "候选必须包含完整 C1–C6 才能安全接受命座。",
        })
    selected_constellations = [
        initial_constellations[item].model_dump(mode="json")
        for item in constellation_ids
        if item in initial_constellations
    ]
    for item in selected_constellations:
        if item.get("mechanic_modifiers") or item.get("q_mode_overrides") or item.get("axis_followup"):
            if mode != "FULL" and selected_slot_set != set(ALL_SKILL_SLOTS):
                dependencies.append({
                    "kind": "constellation_mechanic",
                    "reference_id": item["id"],
                    "selected_slots": sorted(selected_slot_set),
                    "required_slots": list(ALL_SKILL_SLOTS),
                })
                blockers.append({
                    "code": "V6_CONSTELLATION_SKILL_DEPENDENCY_UNKNOWN",
                    "message": f"{item['id']} 含结构化技能机制修改，当前无法证明其与未选技能独立。",
                    "reference_id": item["id"],
                    "required_slots": list(ALL_SKILL_SLOTS),
                })

    selection = {
        "mode": mode,
        "skill_slots": slots,
        "constellation_ids": constellation_ids,
        "numeric_target_ids": numeric_target_ids,
        "numeric_source_default": default_source,
        "numeric_source_overrides": dict(overrides),
        "numeric_value_overrides": {
            target_id: format(Decimal(str(value)), "f")
            for target_id, value in numeric_value_overrides.items()
        },
        "include_core_concept": include_core,
        "include_states": include_states,
    }
    blockers.extend(_accepted_scope_blockers(selection, context))
    public_plan: dict[str, Any] = {
        "draft_state": "STALE" if stale else "CURRENT" if draft_record is not None else "NEW",
        "target_draft": {
            "draft_id": draft_record.draft_id if draft_record is not None else None,
            "revision": draft_record.revision if draft_record is not None else None,
            "will_create": draft_record is None and not context.get("existing_draft_ids"),
            "source": context["source_kind"],
        },
        "selection": selection,
        "replaces": (
            ["完整技能组", "创作要求", "核心玩法构思", "资源与 Typed State", "全部初始数值/所选 Stage C 校准", "C1–C6"]
            if mode == "FULL" else [
                *[f"技能 {slot}" for slot in slots],
                *(["核心玩法构思"] if include_core else []),
                *(["Typed State 定义"] if include_states else []),
                *[f"数值目标 {target_id}" for target_id in numeric_target_ids],
                *[f"命座 {item}" for item in constellation_ids],
            ]
        ),
        "preserves": (
            ["草稿 ID", "现有成长设置", "Runtime/Canon 状态"]
            if mode == "FULL" else [
                *[f"未选技能 {slot}" for slot in ALL_SKILL_SLOTS if slot not in slots],
                *[f"未选命座 {f'C{index}'}" for index in range(1, 7) if f"C{index}" not in constellation_ids],
                *[f"未选数值目标 {target_id}" for target_id in context["targets"] if target_id not in selected_ids],
                "未选核心构思、状态、成长设置与审核决定",
            ]
        ),
        "dependencies": dependencies,
        "numeric_sources": source_map,
        "blockers": blockers,
        "known_issues": [],
        "invalidated_mechanic_decisions": [],
        "warnings": [
            "Runtime 机制验证尚未执行；保存只更新 Authoring Draft，不发布 Canon，也不代表创作定稿。",
        ],
        "_selected_numeric_values": selected_numeric_values,
        "_selected_constellations": selected_constellations,
    }

    if not blockers and not stale and not context.get("existing_draft_ids"):
        merged = merge_v6_candidate_selection(draft_record, candidate, public_plan, run)
        if merged.numeric is not None:
            resolved_numeric, numeric_blockers, known_issues = _validate_partial_numeric_merge(
                current,
                merged,
                run=run,
                context=context,
                selection=selection,
            )
            blockers.extend(numeric_blockers)
            public_plan["known_issues"] = known_issues
            public_plan["_resolved_numeric"] = resolved_numeric
            if known_issues:
                public_plan["warnings"].append(
                    f"当前草稿保留 {len(known_issues)} 项与本次选择无关的既有数值问题；它们不阻断本次保存，但仍阻断定稿。"
                )
            for item in merged.numeric.constellations:
                if constellation_mechanic_binding_fingerprint(item) is not None and constellation_mechanic_status(item) != "CURRENT":
                    blockers.append({
                        "code": "V6_CONSTELLATION_MECHANIC_BINDING_INVALID",
                        "message": f"命座 {item.id} 的结构化效果与可读内容不一致。",
                        "reference_id": item.id,
                    })
        invalidated_decisions = public_plan.get("_invalidated_mechanic_decisions", [])
        public_plan["invalidated_mechanic_decisions"] = invalidated_decisions
        if invalidated_decisions:
            identifiers = sorted({item["decision_id"] for item in invalidated_decisions})
            public_plan["warnings"].append(
                "完整采纳会使已批准机制决定的来源发生变化；这些规则不会应用，需按新机制重新审核："
                + "、".join(identifiers)
                + "。"
            )
    public_plan["blockers"] = blockers
    return public_plan


def v6_candidate_acceptance_fingerprint(
    *,
    run_id: str,
    draft_id: str,
    source_fingerprint: str,
    candidate_fingerprint: str,
    selection: Mapping[str, Any],
) -> str:
    """Identify one normalized candidate scope for a specific source and Draft."""

    normalized_selection = {
        "mode": selection.get("mode"),
        "skill_slots": sorted(selection.get("skill_slots", [])),
        "constellation_ids": sorted(selection.get("constellation_ids", [])),
        "numeric_target_ids": sorted(selection.get("numeric_target_ids", [])),
        "numeric_source_default": selection.get("numeric_source_default"),
        "numeric_source_overrides": dict(sorted(
            selection.get("numeric_source_overrides", {}).items()
        )) if isinstance(selection.get("numeric_source_overrides", {}), Mapping) else None,
        "numeric_value_overrides": dict(sorted(
            selection.get("numeric_value_overrides", {}).items()
        )) if isinstance(selection.get("numeric_value_overrides", {}), Mapping) else None,
        "include_core_concept": selection.get("include_core_concept"),
        "include_states": selection.get("include_states"),
    }
    return _content_sha256({
        "schema": "combat-v6-candidate-acceptance/1",
        "run_id": run_id,
        "draft_id": draft_id,
        "source_fingerprint": source_fingerprint,
        "candidate_fingerprint": candidate_fingerprint,
        "selection": normalized_selection,
    })


def _accepted_scope_blockers(
    selection: Mapping[str, Any],
    context: Mapping[str, Any],
) -> list[dict[str, Any]]:
    """Prevent an accepted Run scope from being replayed against a newer revision.

    The caller runs this planner inside the same IMMEDIATE transaction that performs
    Draft CAS and appends the audit, so two concurrent requests cannot both observe
    the same unaccepted scope.
    """

    history = context.get("acceptance_history", [])
    if not isinstance(history, list) or not history:
        return []

    run_id = context.get("run_id")
    draft_id = context.get("target_draft_id")
    source_fingerprint = context.get("source_fingerprint")
    candidate_fingerprint = context.get("candidate_fingerprint")
    if not all(isinstance(value, str) and value for value in (
        run_id, draft_id, source_fingerprint, candidate_fingerprint,
    )):
        return [_acceptance_history_blocker()]

    allowed_numeric_targets = set(context.get("targets", {}))
    current_scope = _acceptance_scope(selection, allowed_numeric_targets)
    if current_scope is None:
        return [_acceptance_history_blocker()]

    accepted_scopes: list[dict[str, Any]] = []
    for audit in history:
        if not isinstance(audit, Mapping):
            return [_acceptance_history_blocker()]
        if (
            audit.get("draft_id") != draft_id
            or audit.get("candidate_fingerprint") != candidate_fingerprint
            or audit.get("source_fingerprint", source_fingerprint) != source_fingerprint
        ):
            return [_acceptance_history_blocker()]
        prior_selection = audit.get("selection")
        if not isinstance(prior_selection, Mapping):
            return [_acceptance_history_blocker()]
        prior_scope = _acceptance_scope(prior_selection, allowed_numeric_targets)
        if prior_scope is None:
            return [_acceptance_history_blocker()]
        recorded_fingerprint = audit.get("acceptance_fingerprint")
        if recorded_fingerprint is not None:
            expected_fingerprint = v6_candidate_acceptance_fingerprint(
                run_id=run_id,
                draft_id=draft_id,
                source_fingerprint=source_fingerprint,
                candidate_fingerprint=candidate_fingerprint,
                selection=prior_selection,
            )
            if recorded_fingerprint != expected_fingerprint:
                return [_acceptance_history_blocker()]
        accepted_scopes.append(prior_scope)

    if selection["mode"] == "FULL" and any(
        scope["mode"] == "PARTIAL" for scope in accepted_scopes
    ):
        return [{
            "code": "V6_FULL_AFTER_PARTIAL_NOT_ALLOWED",
            "message": "此 Run 已有局部内容写入 Draft；当前合同只允许继续采纳尚未接受的局部范围，完整替换必须从新的 V6 Run 开始。",
            "required_fields": [],
            "required_slots": [],
        }]

    for prior_scope in accepted_scopes:
        overlap = {
            "skill_slots": sorted(current_scope["skill_slots"] & prior_scope["skill_slots"]),
            "constellation_ids": sorted(current_scope["constellation_ids"] & prior_scope["constellation_ids"]),
            "numeric_target_ids": sorted(current_scope["numeric_target_ids"] & prior_scope["numeric_target_ids"]),
            "include_core_concept": current_scope["include_core_concept"] and prior_scope["include_core_concept"],
            "include_states": current_scope["include_states"] and prior_scope["include_states"],
        }
        if any((
            overlap["skill_slots"],
            overlap["constellation_ids"],
            overlap["numeric_target_ids"],
            overlap["include_core_concept"],
            overlap["include_states"],
        )):
            return [{
                "code": "V6_CANDIDATE_SCOPE_ALREADY_ACCEPTED",
                "message": "本次选择与同一候选 Run 已成功采纳的范围重叠；不能重复写入 Draft 修订或采纳审计。",
                "accepted_scope": overlap,
                "required_fields": [],
                "required_slots": [],
            }]
    return []


def _acceptance_scope(
    selection: Mapping[str, Any],
    allowed_numeric_targets: set[str],
) -> dict[str, Any] | None:
    mode = selection.get("mode")
    if mode not in {"FULL", "PARTIAL"}:
        return None

    def read_set(field: str, allowed: set[str]) -> set[str] | None:
        raw_value = selection.get(field, [])
        if (
            not isinstance(raw_value, list)
            or any(not isinstance(item, str) for item in raw_value)
            or len(raw_value) != len(set(raw_value))
            or set(raw_value) - allowed
        ):
            return None
        return set(raw_value)

    slots = read_set("skill_slots", set(ALL_SKILL_SLOTS))
    constellations = read_set("constellation_ids", {f"C{index}" for index in range(1, 7)})
    numeric_targets = read_set("numeric_target_ids", allowed_numeric_targets)
    include_core = selection.get("include_core_concept", False)
    include_states = selection.get("include_states", False)
    numeric_source_default = selection.get("numeric_source_default", "INITIAL")
    numeric_source_overrides = selection.get("numeric_source_overrides", {})
    numeric_value_overrides = selection.get("numeric_value_overrides", {})
    if (
        slots is None or constellations is None or numeric_targets is None
        or not isinstance(include_core, bool) or not isinstance(include_states, bool)
        or numeric_source_default not in {"INITIAL", "CALIBRATED"}
        or not isinstance(numeric_source_overrides, Mapping)
        or any(
            not isinstance(key, str)
            or key not in allowed_numeric_targets
            or value not in {"INITIAL", "CALIBRATED"}
            for key, value in numeric_source_overrides.items()
        )
        or not isinstance(numeric_value_overrides, Mapping)
        or any(
            not isinstance(key, str)
            or key not in allowed_numeric_targets
            or not isinstance(value, (str, int, float, Decimal))
            or isinstance(value, bool)
            for key, value in numeric_value_overrides.items()
        )
    ):
        return None
    if mode == "FULL":
        slots = set(ALL_SKILL_SLOTS)
        constellations = {f"C{index}" for index in range(1, 7)}
        numeric_targets = set(allowed_numeric_targets)
        include_core = True
        include_states = True
    elif not any((slots, constellations, numeric_targets, include_core, include_states)):
        return None
    return {
        "mode": mode,
        "skill_slots": slots,
        "constellation_ids": constellations,
        "numeric_target_ids": numeric_targets,
        "include_core_concept": include_core,
        "include_states": include_states,
    }


def _acceptance_history_blocker() -> dict[str, Any]:
    return {
        "code": "V6_ACCEPTANCE_HISTORY_UNVERIFIABLE",
        "message": "现有采纳审计无法与当前 Draft、候选及角色来源指纹核对；为避免重复写入，本次采纳已拒绝。",
        "required_fields": [],
        "required_slots": [],
    }

def merge_v6_candidate_selection(
    current_record: Any | None,
    candidate: CombatAuthoringDraftV1,
    plan: Mapping[str, Any],
    run: Any,
) -> CombatAuthoringDraftV1:
    """Merge only the explicitly selected V6 fields into an existing Draft."""

    selection = plan["selection"]
    full = selection["mode"] == "FULL"
    current = (
        CombatAuthoringDraftV1.model_validate(current_record.payload)
        if current_record is not None else None
    )
    merged = (
        current.model_copy(deep=True)
        if current is not None
        else candidate.model_copy(deep=True)
    )
    merged.run_id = current.run_id if current is not None else run.run_id
    if current is not None:
        merged.source_artifact_id = current.source_artifact_id

    if selection["include_core_concept"]:
        merged.combat_identity = copy.deepcopy(candidate.combat_identity)
        merged.core_concept = copy.deepcopy(candidate.core_concept)
        if full:
            merged.mechanism_notes = copy.deepcopy(candidate.mechanism_notes)
            merged.mechanism_gap = candidate.mechanism_gap

    selected_slots = set(selection["skill_slots"])
    for slot in selected_slots:
        if slot in candidate.skills:
            merged.skills[slot] = candidate.skills[slot]
        if slot == "r":
            merged.r_status = candidate.r_status
            if candidate.r_status == "NO_SKILL":
                merged.skills.pop("r", None)

    if selection["include_states"]:
        merged.states = copy.deepcopy(candidate.states)
        merged.typed_states = copy.deepcopy(candidate.typed_states)
        merged.typed_states_binding_fingerprint = candidate.typed_states_binding_fingerprint

    if full:
        merged.creative_brief = candidate.creative_brief
        merged.typed_mechanic_program = copy.deepcopy(candidate.typed_mechanic_program)
        merged.typed_mechanic_source_fingerprint = candidate.typed_mechanic_source_fingerprint
        merged.standard_growth_curve = copy.deepcopy(
            current.standard_growth_curve if current and current.standard_growth_curve else candidate.standard_growth_curve
        )
        merged.skill_growth_curves = {}
        merged.stage_c_proposal = None

    selected_numeric = {
        item["authoring_id"]: AuthoringNumericEntry.model_validate(item)
        for item in plan.get("_selected_numeric_values", [])
    }
    if full:
        values = list(selected_numeric.values())
        constellations = [
            AuthoringConstellation.model_validate(item)
            for item in plan.get("_selected_constellations", [])
        ]
        rotations = list(candidate.numeric.rotations if candidate.numeric is not None else [])
    else:
        existing = {
            item.authoring_id: item
            for item in (current.numeric.values if current is not None and current.numeric is not None else [])
        }
        existing.update(selected_numeric)
        values = list(existing.values())
        existing_constellations = {
            item.id: item
            for item in (current.numeric.constellations if current is not None and current.numeric is not None else [])
        }
        existing_constellations.update({
            item["id"]: AuthoringConstellation.model_validate(item)
            for item in plan.get("_selected_constellations", [])
        })
        constellations = list(existing_constellations.values())
        rotations = list(current.numeric.rotations if current is not None and current.numeric is not None else [])

    if full or selected_numeric or plan.get("_selected_constellations") or (current is not None and current.numeric is not None):
        merged.numeric = CombatAuthoringNumericIRV1(
            values=values,
            constellations=constellations,
            rotations=rotations,
        )
    if full:
        merged.approved_mechanic_decisions, invalidated = reconcile_applied_decisions(merged)
        if isinstance(plan, dict):
            plan["_invalidated_mechanic_decisions"] = invalidated
    return merged
