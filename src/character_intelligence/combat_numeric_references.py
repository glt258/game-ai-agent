"""Resolve authoring numbers against saved mechanism objects, without guessing by names.

This is the reference adapter for the existing AuthoringNumeric IR. Targets reuse
NumericTargetIR; readable legacy drafts remain authoring evidence, not proof that
their effects have a Runtime consumer.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from pydantic import ValidationError

from .combat_mechanic_decisions import active_decision_rules
from .combat_skillkit_creative_ir import (
    CombatAuthoringDraftV1,
    CombatAuthoringNumericIRV1,
    NumericTargetIR,
    _numeric_targets_for_skill,
    authoring_mechanic_program_status,
    authoring_skill_mechanic_status,
    authoring_states_binding_fingerprint,
    concept_ir_from_payload,
    constellation_mechanic_status,
    expand_authoring_numeric_curve,
    numeric_action_target_id,
    stable_mechanic_action_id,
    stable_mechanic_group_id,
)

_UNITS = {
    "damage": {"percent_atk", "%ATK", "%atk", "%", "%攻击力"},
    "per_resource_damage": {"percent_atk_per_resource", "%ATK/层", "%atk/层"},
    "percent": {"percent", "%"},
    "count": {"resource_units", "层", "点", "次", "charges", "stacks"},
    "seconds": {"seconds", "秒", "s"},
    "milliseconds": {"milliseconds", "毫秒", "ms"},
    "flat": {"flat", "固定数值"},
    "ratio": {"ratio", "倍率比", "x"},
}
_MAGNITUDES = {"damage", "heal", "shield", "resource_gain", "resource_spend"}
def _parameter_consumers(value: Any, parameter_id: str, path: str = "rules") -> list[str]:
    """Locate actual typed operands, excluding parameter declarations themselves."""
    if isinstance(value, list):
        return [found for index, item in enumerate(value) for found in _parameter_consumers(item, parameter_id, f"{path}.{index}")]
    if not isinstance(value, dict):
        return []
    result = []
    for key, item in value.items():
        if key.endswith("parameter_id") and item == parameter_id:
            result.append(f"{path}.{key}")
        elif isinstance(item, (dict, list)):
            result.extend(_parameter_consumers(item, parameter_id, f"{path}.{key}"))
    return result


@dataclass
class NumericReferenceCatalog:
    """One exact target inventory for prompting, validation and persisted recovery."""

    targets: dict[str, dict[str, Any]] = field(default_factory=dict)
    aliases: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    objects: list[dict[str, Any]] = field(default_factory=list)
    gaps: list[dict[str, Any]] = field(default_factory=list)
    saved: dict[str, Any] = field(default_factory=dict)
    non_numeric_aliases: dict[str, str] = field(default_factory=dict)
    approved_rebindings: dict[str, str] = field(default_factory=dict)

    def semantic_candidates(self, entry: Any) -> set[str]:
        """Do not infer a mechanism from a free-form authoring ID or label."""
        return set()

    def add(self, target_spec: NumericTargetIR, *, kind: str, units: set[str], **metadata: Any) -> None:
        self.targets[target_spec.key] = {
            **target_spec.as_prompt_value(default_growth_curve_id=None),
            "kind": kind,
            "allowed_units": sorted(units),
            "runtime_status": "AUTHORING_ONLY",
            "growth_scaled": target_spec.growth_scaled,
            "growth_policy": "REQUIRED" if target_spec.growth_scaled else "FIXED",
            "required": False,
            **metadata,
        }
        semantic_source = {key: value for key, value in self.targets[target_spec.key].items()
                           if key not in {"source_attempt_id", "runtime_status"}}
        self.targets[target_spec.key]["source_fingerprint"] = hashlib.sha256(json.dumps(semantic_source, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        self.aliases[target_spec.key].add(target_spec.key)

    def prompt_value(self) -> dict[str, Any]:
        targets = [self.targets[key] for key in sorted(self.targets)]
        objects = sorted(self.objects, key=lambda item: (str(item.get("type", "")), str(item.get("id", ""))))
        return {
            "catalog_digest": self.digest,
            "objects": objects,
            "targets": [target for target in targets if target.get("eligible", True)],
            "unresolved_targets": [target for target in targets if not target.get("eligible", True)],
            "gaps": sorted(self.gaps, key=lambda item: (str(item.get("field_path", "")), str(item.get("rule_code", "")))),
        }

    @property
    def digest(self) -> str:
        return hashlib.sha256(json.dumps(self.targets, sort_keys=True, ensure_ascii=False).encode()).hexdigest()

    def expand(self, proposal: CombatAuthoringNumericIRV1, standard_curve: Any) -> CombatAuthoringNumericIRV1:
        """Apply the existing curve implementation only to targets that actually scale."""
        expanded = []
        for entry in proposal.values:
            target = self.targets.get(entry.target_id or "")
            if target and entry.target_fingerprint and entry.target_fingerprint != target["source_fingerprint"]:
                expanded.append(entry)
                continue
            policy = target["growth_policy"] if target else "OPTIONAL"
            declared_growth = entry.level_12 is not None or entry.level_15 is not None or bool(entry.level_values)
            if policy == "REQUIRED" or (policy in {"OPTIONAL", "LEGACY"} and declared_growth):
                entry = expand_authoring_numeric_curve(CombatAuthoringNumericIRV1(values=[entry]), standard_curve).values[0]
            expanded.append(entry)
        return proposal.model_copy(update={"values": expanded})

    def resolve(self, proposal: CombatAuthoringNumericIRV1) -> tuple[CombatAuthoringNumericIRV1, list[dict[str, Any]]]:
        """Bind exact IDs/declared references; never infer an action from a label.

        Old parameter conventions are accepted only when they select one target.
        Values, units, labels and growth are preserved byte-for-byte by model_copy.
        """
        values = []
        errors = []
        for index, entry in enumerate(proposal.values):
            candidates = self.aliases.get(entry.authoring_id, set()) or self.semantic_candidates(entry)
            target_id = entry.target_id
            if target_id is not None and target_id not in self.targets and len(self.aliases.get(target_id, set())) == 1:
                target_id = next(iter(self.aliases[target_id]))
            if target_id is None and len(candidates) == 1:
                target_id = next(iter(candidates))
            target = self.targets.get(target_id or "")
            reason = None
            saved = self.saved.get(entry.authoring_id)
            if (
                saved is not None
                and saved.target_id
                and target_id != saved.target_id
                and self.approved_rebindings.get(entry.authoring_id) != target_id
            ):
                reason = "NUMERIC_EXISTING_BINDING_CHANGED"
            elif target is None:
                reason = "NUMERIC_DYNAMIC_QUANTITY_NOT_PARAMETER" if entry.authoring_id in self.non_numeric_aliases else "NUMERIC_TARGET_UNKNOWN" if entry.target_id else "NUMERIC_TARGET_REFERENCE_REQUIRED"
            elif candidates and target_id not in candidates:
                reason = "NUMERIC_AUTHORING_TARGET_BINDING_MISMATCH"
            elif target.get("saved_authoring_id") not in {None, entry.authoring_id}:
                reason = "NUMERIC_SAVED_TARGET_ID_MISMATCH"
            elif not target.get("eligible", True):
                reason = "NUMERIC_TARGET_DEFINITION_REQUIRED"
            elif entry.unit not in target["allowed_units"]:
                reason = "NUMERIC_TARGET_UNIT_MISMATCH"
            elif entry.target_fingerprint is not None and entry.target_fingerprint != target["source_fingerprint"]:
                reason = "NUMERIC_TARGET_SOURCE_CHANGED"
            elif target.get("fixed_value") is not None and entry.value != Decimal(target["fixed_value"]):
                reason = "NUMERIC_FIXED_MECHANIC_VALUE_CHANGED"
            elif target["growth_policy"] == "FIXED" and any(value is not None and value != entry.value for value in [entry.level_12, entry.level_15, *entry.level_values]):
                reason = "NUMERIC_TARGET_GROWTH_UNSUPPORTED"
            if reason:
                owner = re.match(r"^(basic_attack|normal_attack|ba|passive|support|e|q|r|c[1-6])_", entry.authoring_id)
                owner_id = {"ba": "basic_attack", "normal_attack": "basic_attack"}.get(owner[1], owner[1]) if owner else None
                source_path = target.get("field_path") if target else self.non_numeric_aliases.get(entry.authoring_id)
                if source_path is None and owner_id:
                    source_path = f"numeric.constellations.{owner_id.upper()}.effect" if owner_id.startswith('c') else f"skills.{owner_id}.actions"
                definition_messages = [gap['message'] for gap in self.gaps
                                       if gap.get('target_id') == target_id or (source_path and gap['field_path'] == source_path)] if target else []
                if reason == "NUMERIC_DYNAMIC_QUANTITY_NOT_PARAMETER":
                    message = "该机制消耗当时全部可用资源，不是固定层数参数；需要审核这项数值与机制的冲突。"
                elif reason == "NUMERIC_AUTHORING_TARGET_BINDING_MISMATCH":
                    message = "该参数编号已对应另一个具体作用点；当前引用指向不同机制，不能仅凭单位相同接受。"
                elif reason == "NUMERIC_TARGET_DEFINITION_REQUIRED":
                    message = '；'.join(definition_messages) or "对应机制的公式、单位或资源授权尚未确定，需要先审核机制。"
                elif reason == "NUMERIC_TARGET_UNIT_MISMATCH":
                    message = "参数单位不符合该机制的量纲。"
                elif target is None:
                    message = "必须关联一个明确的机制目标；当前证据不足或存在多个作用点。"
                else:
                    message = "参数来源、固定值或成长与当前机制不一致。"
                errors.append({
                    "field_path": f"values[{index}].{'unit' if reason.endswith('UNIT_MISMATCH') else 'target_fingerprint' if reason == 'NUMERIC_TARGET_SOURCE_CHANGED' else 'value' if reason == 'NUMERIC_FIXED_MECHANIC_VALUE_CHANGED' else 'target_id'}",
                    "authoring_id": entry.authoring_id, "target_id": entry.target_id,
                    "unit": entry.unit, "rule_code": reason,
                    "candidate_target_ids": sorted(candidates),
                    "allowed_units": target["allowed_units"] if target else [],
                    "expected_fixed_value": target.get("fixed_value") if target else None,
                    "source_path": source_path,
                    "message": message,
                })
                values.append(entry)
            else:
                # A legacy inventory entry is an identity reference, not evidence
                # of a mechanism binding. Preserve its unbound storage shape.
                values.append(entry if target["kind"] == "saved_parameter" and entry.target_id is None
                              else entry.model_copy(update={"target_id": target_id, "target_fingerprint": target["source_fingerprint"]}))
        return proposal.model_copy(update={"values": values}), errors


def merge_reference_repair(original: CombatAuthoringNumericIRV1, repair: CombatAuthoringNumericIRV1, *, locked_ids: set[str] | None = None, missing_targets: set[str] | None = None) -> CombatAuthoringNumericIRV1:
    """A reference repair may only select targets; it cannot reroll numeric design."""
    originals = {entry.authoring_id: entry for entry in original.values}
    replacements = {}
    additions = []
    if repair.constellations or repair.rotations:
        raise ValueError("numeric reference repair escaped its scope")
    for entry in repair.values:
        before = originals.get(entry.authoring_id)
        if before is None:
            if entry.target_id not in (missing_targets or set()):
                raise ValueError("numeric reference repair added an undeclared target")
            additions.append(entry)
            continue
        if before.model_dump(exclude={"target_id", "target_fingerprint"}) != entry.model_dump(exclude={"target_id", "target_fingerprint"}):
            raise ValueError("numeric reference repair changed a value, unit, growth, label or parameter ID")
        if entry.authoring_id in (locked_ids or set()) and entry.target_id != before.target_id:
            raise ValueError("numeric reference repair changed an already valid binding")
        replacements[entry.authoring_id] = entry
    retained = [replacements.get(entry.authoring_id, entry) for entry in original.values]
    covered = {entry.target_id for entry in retained if entry.target_id}
    if any(entry.target_id in covered for entry in additions):
        raise ValueError("numeric reference repair added a duplicate target")
    return original.model_copy(update={"values": retained + additions})


def build_authoring_numeric_catalog(draft: CombatAuthoringDraftV1, audits: list[Any] | None = None) -> NumericReferenceCatalog:
    """Build targets from persisted typed mechanisms; prose remains display-only."""
    catalog = NumericReferenceCatalog()
    concept = None
    if draft.core_concept:
        try:
            concept = concept_ir_from_payload(dict(draft.core_concept))
        except (ValidationError, ValueError, TypeError):
            catalog.gaps.append({
                "field_path": "core_concept",
                "rule_code": "TYPED_CONCEPT_UNAVAILABLE",
                "blocking_numeric": True,
                "message": "核心玩法没有可验证的结构化契约；保留原文，不从描述推断资源权限。",
            })

    resources = {item.resource_id: item for item in concept.resources} if concept is not None else {}
    typed_states_current = (
        draft.typed_states is not None
        and authoring_states_binding_fingerprint(draft) == draft.typed_states_binding_fingerprint
    )
    state_ids = {item.state_id for item in draft.typed_states or []} if typed_states_current else set()
    state_sources: dict[str, list[dict[str, Any]]] = defaultdict(list)
    resource_relations: dict[str, list[dict[str, Any]]] = defaultdict(list)

    if draft.states and draft.typed_states is None:
        catalog.gaps.append({
            "field_path": "states",
            "rule_code": "TYPED_STATE_SOURCE_MISSING",
            "blocking_numeric": True,
            "message": "草稿保留了状态文本但没有可靠的 Typed State 来源；状态生命周期和时长目标未推断。",
        })
    elif draft.typed_states is not None and not typed_states_current:
        catalog.gaps.append({
            "field_path": "typed_states",
            "rule_code": "TYPED_STATE_SOURCE_STALE",
            "blocking_numeric": True,
            "message": "状态文本或 Typed State 已变化；请在现有编辑流程中确认结构化状态后再生成数值目标。",
        })

    for state in draft.typed_states or []:
        catalog.objects.append({"type": "typed_state", **state.model_dump(mode="json")})
    for resource_id, resource in resources.items():
        catalog.objects.append({
            "type": "resource",
            **resource.model_dump(mode="json"),
            "relations": resource_relations[resource_id],
        })
        if resource.accumulates:
            key = f"resource_{resource_id}_cap"
            catalog.add(
                NumericTargetIR(key, f"resources.{resource_id}.cap", "resource_units", f"{resource.name} 容量上限"),
                kind="resource_cap",
                units=_UNITS["count"],
                required=True,
                resource_id=resource_id,
            )

    typed_action_by_target: dict[str, dict[str, Any]] = {}
    for slot, readable_skill in draft.skills.items():
        typed_skill = readable_skill.typed_mechanic
        if typed_skill is None:
            if readable_skill.actions or readable_skill.required_numeric_fields:
                catalog.gaps.append({
                    "field_path": f"skills.{slot}",
                    "rule_code": "TYPED_MECHANIC_SOURCE_MISSING",
                    "blocking_numeric": True,
                    "message": f"{readable_skill.name or slot} 只有可读文本，没有可唯一验证的 Typed Skill IR；数值目标未从描述推断。",
                })
            continue
        binding_status = authoring_skill_mechanic_status(readable_skill)
        if binding_status != "CURRENT":
            catalog.gaps.append({
                "field_path": f"skills.{slot}",
                "rule_code": "TYPED_MECHANIC_TEXT_OUT_OF_SYNC",
                "blocking_numeric": True,
                "message": f"{readable_skill.name or slot} 的触发条件或动作文本已变化，尚未确认与已保存结构化机制一致；旧 Typed IR 不参与数值目标生成。",
            })
            continue
        if typed_skill.status == "NO_SKILL":
            catalog.objects.append({"type": "skill", "id": slot, "status": "NO_SKILL"})
            continue

        catalog.objects.append({
            "type": "skill",
            "id": slot,
            "status": typed_skill.status,
            "name": readable_skill.name,
            "role_in_loop": typed_skill.role_in_loop,
            "input_type": typed_skill.input_type,
            "trigger": typed_skill.trigger,
        })
        target_definitions = {item.key: item for item in _numeric_targets_for_skill(slot, typed_skill)}
        groups = [(None, typed_skill.actions)] + [(mode, mode.actions) for mode in typed_skill.modes]
        for mode, actions in groups:
            group_id = stable_mechanic_group_id(mode)
            for action in actions:
                if action.kind not in _MAGNITUDES | {"resource_gain", "resource_spend"}:
                    if action.kind in {"state_apply", "state_consume", "state_clear"}:
                        referenced_state = action.reference_id
                        path = f"skills.{slot}.mechanic_ir.{group_id}.actions"
                        if not typed_states_current or referenced_state not in state_ids:
                            catalog.gaps.append({
                                "field_path": path,
                                "rule_code": "TYPED_STATE_REFERENCE_UNRESOLVED",
                                "blocking_numeric": True,
                                "state_id": referenced_state,
                                "message": f"{slot} 引用了没有当前 Typed State 定义的状态 {referenced_state}；没有从文字补造状态。",
                            })
                        else:
                            state_sources[referenced_state].append({
                                "skill_slot": slot,
                                "kind": action.kind,
                                "machine_event": action.machine_event,
                                "operation": getattr(action, "state_operation", None),
                            })
                    continue

                if (
                    action.kind == "resource_spend"
                    and getattr(action, "spend_policy", None) == "ALL_AVAILABLE"
                ):
                    resource = resources.get(action.reference_id)
                    resource_relations[action.reference_id].append({
                        "skill_slot": slot,
                        "action_id": stable_mechanic_action_id(slot, group_id, action),
                        "operation": action.kind,
                        "machine_event": action.machine_event,
                    })
                    if resource is None:
                        catalog.gaps.append({
                            "field_path": f"skills.{slot}.mechanic_ir.{group_id}.actions",
                            "rule_code": "RESOURCE_REFERENCE_UNDECLARED",
                            "blocking_numeric": True,
                            "message": f"{slot} 的结构化动作引用了未在核心玩法中声明的资源 {action.reference_id}。",
                        })
                    elif slot not in resource.spent_by_slots:
                        catalog.gaps.append({
                            "field_path": f"skills.{slot}.mechanic_ir.{group_id}.actions",
                            "rule_code": "RESOURCE_DIRECTION_CONFLICT",
                            "blocking_numeric": True,
                            "resource_id": resource.resource_id,
                            "message": f"{slot} 的 {action.kind} 不在 Stage A 对资源 {resource.name} 的授权槽位中。",
                        })
                    continue

                if (
                    action.kind == "damage"
                    and getattr(action, "dynamic_scaling", None) is not None
                    and not action.dynamic_scaling.include_base
                ):
                    continue

                target_id = numeric_action_target_id(slot, group_id, action)
                target_spec = target_definitions.get(target_id)
                if target_spec is None:
                    catalog.gaps.append({
                        "field_path": f"skills.{slot}.mechanic_ir.{group_id}",
                        "rule_code": "TYPED_NUMERIC_TARGET_COMPILER_MISMATCH",
                        "blocking_numeric": True,
                        "target_id": target_id,
                        "message": "Typed Skill IR 中的数值动作没有对应编译器 NumericTarget；不能创建并行目标。",
                    })
                    continue

                eligible = action.machine_event is not None
                if action.machine_event is None:
                    catalog.gaps.append({
                        "field_path": target_spec.field_path,
                        "target_id": target_id,
                        "rule_code": "ACTION_RUNTIME_GAP",
                        "blocking_numeric": True,
                        "message": "该动作尚未映射到可执行 Runtime 事件；数值仍保留为设计内容，不能作为可执行目标接受。",
                    })
                metadata = {
                    "skill_slot": slot,
                    "group_id": group_id,
                    "action_id": stable_mechanic_action_id(slot, group_id, action),
                    "action_kind": action.kind,
                    "machine_event": action.machine_event,
                    "trigger_text": action.trigger_text,
                    "target": action.target,
                    "reference_id": getattr(action, "reference_id", None),
                    "condition_state_id": getattr(action, "condition_state_id", None),
                    "numeric_semantics": "damage_multiplier" if action.kind == "damage" else action.kind,
                }
                allowed_units = _UNITS["damage"] if action.kind == "damage" else (
                    _UNITS["flat"] | _UNITS["damage"] if action.kind in {"heal", "shield"} else _UNITS["count"]
                )
                if action.kind in {"resource_gain", "resource_spend"}:
                    resource = resources.get(action.reference_id)
                    direction = "gained_by_slots" if action.kind == "resource_gain" else "spent_by_slots"
                    resource_relations[action.reference_id].append({
                        "skill_slot": slot,
                        "action_id": metadata["action_id"],
                        "operation": action.kind,
                        "machine_event": action.machine_event,
                    })
                    if resource is None:
                        eligible = False
                        catalog.gaps.append({
                            "field_path": target_spec.field_path,
                            "target_id": target_id,
                            "rule_code": "RESOURCE_REFERENCE_UNDECLARED",
                            "blocking_numeric": True,
                            "message": f"{slot} 的结构化动作引用了未在核心玩法中声明的资源 {action.reference_id}。",
                        })
                    elif slot not in getattr(resource, direction):
                        eligible = False
                        catalog.gaps.append({
                            "field_path": target_spec.field_path,
                            "target_id": target_id,
                            "rule_code": "RESOURCE_DIRECTION_CONFLICT",
                            "blocking_numeric": True,
                            "resource_id": resource.resource_id,
                            "message": f"{slot} 的 {action.kind} 不在 Stage A 对资源 {resource.name} 的授权槽位中。",
                        })
                elif action.kind == "damage" and action.condition_state_id:
                    if not typed_states_current or action.condition_state_id not in state_ids:
                        eligible = False
                        catalog.gaps.append({
                            "field_path": target_spec.field_path,
                            "target_id": target_id,
                            "rule_code": "DAMAGE_STATE_REFERENCE_UNRESOLVED",
                            "blocking_numeric": True,
                            "state_id": action.condition_state_id,
                            "message": f"{slot} 的条件伤害没有当前 Typed State 定义，不能按普通无条件伤害接受数值。",
                        })
                catalog.objects.append({
                    "type": "action",
                    "id": target_id,
                    "field_path": target_spec.field_path,
                    **metadata,
                })
                catalog.add(
                    target_spec,
                    kind=action.kind,
                    units=allowed_units,
                    required=True,
                    eligible=eligible,
                    runtime_status="EXECUTABLE" if action.machine_event is not None else "RUNTIME_GAP",
                    **metadata,
                )
                typed_action_by_target[target_id] = {"action": action, **metadata}

        action_targets_by_kind: dict[str, list[str]] = defaultdict(list)
        for target_id, metadata in typed_action_by_target.items():
            if metadata["skill_slot"] == slot:
                action_targets_by_kind[metadata["action_kind"]].append(target_id)
        for kind, target_ids in action_targets_by_kind.items():
            if len(target_ids) == 1:
                catalog.aliases[f"{slot}_{kind}"].add(target_ids[0])

        for key, target_spec in target_definitions.items():
            if key in typed_action_by_target:
                continue
            field_name = key.removeprefix(f"skill_{slot}_")
            if key.startswith(f"skill_{slot}_"):
                units = _UNITS["count"] if field_name == "charges" else _UNITS["seconds"]
                catalog.add(
                    target_spec,
                    kind="skill_field",
                    units=units,
                    required=True,
                    skill_slot=slot,
                    activation_cost_mode=typed_skill.activation_cost_mode,
                )
            elif key.startswith(f"mode_{slot}_"):
                catalog.add(
                    target_spec,
                    kind="skill_field",
                    units=_UNITS["seconds"],
                    required=True,
                    skill_slot=slot,
                )

    for state_id, relations in state_sources.items():
        catalog.objects.append({"type": "state_relations", "id": state_id, "relations": relations})

    program = draft.typed_mechanic_program
    program_status = authoring_mechanic_program_status(draft)
    program_states: dict[str, Any] = {}
    if program is not None and program_status != "CURRENT":
        catalog.gaps.append({
            "field_path": "typed_mechanic_program",
            "rule_code": "TYPED_MECHANIC_PROGRAM_STALE",
            "blocking_numeric": True,
            "message": "通用机制程序所绑定的技能或状态来源已变化；其条件规则、事件顺序及参数消费者不参与数值验证。",
        })
    elif program is not None:
        program_payload = program.model_dump(mode="json")
        program_states = {item.state_id: item for item in program.states}
        catalog.objects.append({
            "type": "typed_mechanic_program",
            "schema_version": program.schema_version,
            "states": program_payload["states"],
            "rules": program_payload["rules"],
            "feature_bindings": program_payload["feature_bindings"],
            "capability_gaps": program_payload["capability_gaps"],
        })
        for state_id, state in program_states.items():
            if state.duration_parameter_id and state.duration_parameter_id not in {item.parameter_id for item in program.parameters}:
                catalog.gaps.append({
                    "field_path": f"typed_mechanic_program.states.{state_id}.duration_parameter_id",
                    "rule_code": "MECHANIC_STATE_DURATION_TARGET_MISSING",
                    "blocking_numeric": True,
                    "message": f"通用状态 {state_id} 声明了持续时间参数，但参数定义不存在。",
                })
        for parameter in program.parameters:
            parameter_id = parameter.parameter_id
            consumers = _parameter_consumers(program_payload["rules"], parameter_id)
            # Receipt-scaled damage is lowered from the typed skill, before
            # runtime rules exist. Only a current, explicitly opted-in source
            # can substantiate the coefficient or spend threshold.
            if program.dynamic_resource_scaling_version == "dynamic_resource_scaling_v1":
                for slot, skill in draft.skills.items():
                    if skill.typed_mechanic and authoring_skill_mechanic_status(skill) == "CURRENT":
                        consumers.extend(_parameter_consumers(
                            skill.typed_mechanic.model_dump(mode="json"), parameter_id, f"skills.{slot}",
                        ))
            consumers.extend(
                f"states.{state.state_id}.{field_name}"
                for state in program.states
                for field_name in ("duration_parameter_id", "capacity_parameter_id")
                if getattr(state, field_name) == parameter_id
            )
            if not consumers:
                catalog.gaps.append({
                    "field_path": f"typed_mechanic_program.parameters.{parameter_id}",
                    "rule_code": "NUMERIC_RUNTIME_CONSUMER_MISSING",
                    "blocking_numeric": True,
                    "parameter_id": parameter_id,
                    "message": f"参数 {parameter.purpose} 没有被当前 Generic Mechanic Rule 或状态定义消费。",
                })
                continue
            unit_map = {
                "percent_atk": _UNITS["damage"],
                "percent_atk_per_resource": _UNITS["per_resource_damage"],
                "flat": _UNITS["flat"],
                "seconds": _UNITS["seconds"],
                "milliseconds": _UNITS["milliseconds"],
                "resource_units": _UNITS["count"],
                "count": _UNITS["count"],
                "ratio": _UNITS["ratio"],
            }
            allowed_units = unit_map.get(parameter.unit)
            if allowed_units is None:
                catalog.gaps.append({
                    "field_path": f"typed_mechanic_program.parameters.{parameter_id}",
                    "rule_code": "NUMERIC_PARAMETER_UNIT_UNSUPPORTED",
                    "blocking_numeric": True,
                    "message": f"当前数值目录不支持参数单位 {parameter.unit}。",
                })
                continue
            target_id = f"mechanic_{parameter_id}"
            catalog.add(
                NumericTargetIR(target_id, f"mechanic_program.parameters.{parameter_id}", parameter.unit, parameter.purpose, parameter.growth_scaled),
                kind="runtime_parameter",
                units=allowed_units,
                required=True,
                runtime_status="DECLARED_CONSUMER",
                consumer_paths=consumers,
                runtime_parameter_id=parameter_id,
                skill_slot=parameter.skill_slot,
            )
            catalog.aliases[parameter_id].add(target_id)
            catalog.aliases[target_id].add(target_id)
        for gap in program.capability_gaps:
            catalog.gaps.append({
                "field_path": "typed_mechanic_program.capability_gaps",
                "rule_code": "RUNTIME_CAPABILITY_GAP",
                "blocking_numeric": bool(gap.affects_numeric_simulation),
                "gap_id": gap.gap_id,
                "message": gap.unrepresented_part,
            })

    if typed_states_current:
        program_timed_state_ids = {
            state_id for state_id, state in program_states.items()
            if state.lifecycle == "timed" and state.duration_parameter_id
        }
        for state in draft.typed_states or []:
            if state.lifecycle != "timed" or state.state_id in program_timed_state_ids:
                continue
            key = f"state_{state.state_id}_duration_seconds"
            catalog.add(
                NumericTargetIR(key, f"states.{state.state_id}.duration_seconds", "seconds", f"状态「{state.name}」持续时间"),
                kind="state_duration",
                units=_UNITS["seconds"],
                required=True,
                state_id=state.state_id,
                lifecycle=state.lifecycle,
                state_relations=state_sources.get(state.state_id, []),
            )

    for constellation in draft.numeric.constellations if draft.numeric else []:
        status = constellation_mechanic_status(constellation)
        structured = {
            "q_mode_overrides": [item.model_dump(mode="json") for item in constellation.q_mode_overrides],
            "target_reassignment_on_invalidation": constellation.target_reassignment_on_invalidation,
            "axis_followup": constellation.axis_followup.model_dump(mode="json") if constellation.axis_followup else None,
            "mechanic_modifiers": [item.model_dump(mode="json") for item in constellation.mechanic_modifiers],
        }
        catalog.objects.append({
            "type": "constellation",
            "id": constellation.id,
            "status": status,
            "effect_text": constellation.effect,
            "progression_modifiers": constellation.progression_modifiers,
            **structured,
            "numeric_inference_from_effect_text": False,
        })
        if status == "NEEDS_REVIEW":
            catalog.gaps.append({
                "field_path": f"numeric.constellations.{constellation.id}",
                "rule_code": "CONSTELLATION_TYPED_MECHANIC_TEXT_OUT_OF_SYNC",
                "blocking_numeric": True,
                "message": f"{constellation.id} 的结构化机制与当前效果文本不一致；该提案不会被用作数值目标。",
            })
        for modifier in constellation.mechanic_modifiers:
            if modifier.parameter_id and f"mechanic_{modifier.parameter_id}" not in catalog.targets:
                catalog.gaps.append({
                    "field_path": f"numeric.constellations.{constellation.id}.mechanic_modifiers.{modifier.modifier_id}",
                    "rule_code": "CONSTELLATION_PARAMETER_REFERENCE_UNRESOLVED",
                    "blocking_numeric": True,
                    "parameter_id": modifier.parameter_id,
                    "message": f"{constellation.id} 引用的机制参数 {modifier.parameter_id} 不存在于当前 Typed Mechanic Program。",
                })

    for rule in active_decision_rules(draft, audits or []):
        kind = rule["kind"]
        if kind == "conditional_resource_gain":
            target = catalog.targets.get(rule["target_id"])
            if target:
                target.update(eligible=True, authorized_source_slots=rule["source_slots"], approved_sources=rule["sources"])
                catalog.gaps = [gap for gap in catalog.gaps if not (
                    gap.get("target_id") == rule["target_id"] and gap["rule_code"] == "RESOURCE_DIRECTION_CONFLICT"
                )]
                catalog.aliases[rule["parameter_id"]].add(rule["target_id"])
            continue
        if kind == "authorized_support_entry":
            target = catalog.targets.get(rule.get("target_id", ""))
            if target and target.get("eligible"):
                catalog.aliases[rule["parameter_id"]].add(rule["target_id"])
            continue
        if kind == "not_applicable_fixed_cost":
            target_id = rule.get("target_id")
            target = catalog.targets.get(target_id or "")
            if target and target.get("kind") == "resource_spend":
                field_path = target["field_path"]
                del catalog.targets[target_id]
                for aliases in catalog.aliases.values():
                    aliases.discard(target_id)
                catalog.non_numeric_aliases[rule["parameter_id"]] = field_path
            continue
        if kind in {"independent_damage", "additive_q_body"}:
            removed = {
                key for key, target in catalog.targets.items()
                if target.get("constellation_id") == rule["constellation_id"]
                and target.get("kind") in {"damage", "damage_bonus"}
                and (kind == "additive_q_body" or target.get("semantic_role") == rule["semantic_role"])
            }
            for key in removed:
                del catalog.targets[key]
            for aliases in catalog.aliases.values():
                aliases.difference_update(removed)
            catalog.gaps = [gap for gap in catalog.gaps if gap.get("target_id") not in removed]
        unit = "percent" if kind == "window_multiplier" else "percent_atk_per_resource" if rule.get("per_resource") else "percent_atk"
        units = _UNITS["percent"] if unit == "percent" else _UNITS["per_resource_damage"] if rule.get("per_resource") else _UNITS["damage"]
        catalog.add(
            NumericTargetIR(rule["target_id"], rule["field_path"], unit, kind, kind != "window_multiplier"),
            kind="damage_bonus" if kind in {"additive_q_body", "window_multiplier"} else "damage",
            units=units,
            required=kind != "window_multiplier",
            fixed_value=rule.get("fixed_value"),
            skill_slot=rule["skill_slot"],
            growth_skill_slot=rule["skill_slot"],
            approved_formula=kind,
            approved_sources=rule["sources"],
            numeric_semantics=rule.get("numeric_semantics", {}),
            constellation_id=rule.get("constellation_id"),
            semantic_role=rule.get("semantic_role"),
        )
        catalog.aliases[rule["parameter_id"]].add(rule["target_id"])
        catalog.approved_rebindings[rule["parameter_id"]] = rule["target_id"]
        if kind == "linear_per_resource":
            catalog.gaps = [gap for gap in catalog.gaps if not (
                gap["field_path"] == rule["field_path"] and gap["rule_code"] == "PER_RESOURCE_FORMULA_UNDECLARED"
            )]
        elif kind == "window_multiplier":
            catalog.gaps = [gap for gap in catalog.gaps if not (
                gap["field_path"] == rule["field_path"] and gap["rule_code"] == "DAMAGE_MODIFIER_FORMULA_UNDECLARED"
            )]

    for entry in draft.numeric.values if draft.numeric else []:
        catalog.saved[entry.authoring_id] = entry
        if entry.authoring_id in catalog.non_numeric_aliases:
            continue
        if entry.target_id in catalog.targets:
            catalog.aliases[entry.authoring_id].add(entry.target_id)
        elif entry.authoring_id not in catalog.aliases:
            catalog.gaps.append({
                "field_path": f"numeric.values.{entry.authoring_id}",
                "rule_code": "SAVED_NUMERIC_TARGET_UNRESOLVED",
                "blocking_numeric": True,
                "authoring_id": entry.authoring_id,
                "target_id": entry.target_id,
                "message": f"已保存数值「{entry.label}」保留在草稿中，但没有可证明的当前 Typed Mechanic 目标；未自动重绑或删除。",
            })

    for target in catalog.targets.values():
        source = {
            key: value for key, value in target.items()
            if key not in {"source_fingerprint", "source_attempt_id", "runtime_status"}
        }
        target["source_fingerprint"] = hashlib.sha256(
            json.dumps(source, sort_keys=True, ensure_ascii=False).encode()
        ).hexdigest()
    return catalog
