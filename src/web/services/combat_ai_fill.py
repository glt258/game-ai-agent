"""Fill blank authoring fields from locally verified evidence without rerunning generation."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any
from unicodedata import normalize

from character_intelligence.combat_numeric_references import build_authoring_numeric_catalog
from character_intelligence.combat_skillkit_creative_ir import (
    COMBAT_SKILLKIT_SLOT_LABELS,
    AuthoringConstellation,
    AuthoringDraftSkill,
    CombatAuthoringDraftV1,
    CombatAuthoringNumericIRV1,
    authoring_mechanic_program_status,
    authoring_skill_mechanic_status,
    authoring_states_binding_fingerprint,
    bind_authoring_mechanic_program,
    bind_authoring_skill_mechanic,
    bind_authoring_typed_states,
    extract_authoring_draft,
)

from .combat_design_first_scope import (
    _CONSTELLATION_HEADING,
    _HEADING,
    _SKILL_SECTION_BY_SLOT,
    _section_key,
)
from .combat_skill_references import typed_skill_references


@dataclass
class DraftFill:
    """Work on a private copy. The caller owns source authorization and the revision check."""

    draft: CombatAuthoringDraftV1
    path: str | None
    filled: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)

    def wants(self, path: str) -> bool:
        return self.path is None or self.path == path or self.path.startswith(path + ".")

    def skip(self, message: str) -> None:
        if message not in self.skipped:
            self.skipped.append(message)

    def add_core(self, source: CombatAuthoringDraftV1) -> None:
        if self.draft.core_concept or not self.wants("core_concept") or not source.core_concept:
            return
        # Do not silently remap resources when a previously edited skill uses
        # a different identifier. Retain the original action and its diagnostic.
        resources = {item["resource_id"] for item in source.core_concept.get("resources", [])}
        for slot, skill in self.draft.skills.items():
            if any(kind == "resource" and key not in resources for kind, key in typed_skill_references(skill)):
                self.skip(f"{COMBAT_SKILLKIT_SLOT_LABELS[slot]}引用的资源与原方案不同。保留已有技能，需要确认是否使用同一种资源。")
        self.draft.core_concept = source.core_concept
        self.filled.append("核心玩法")

    def _attach_states(self, skill: AuthoringDraftSkill, source: CombatAuthoringDraftV1) -> bool:
        """Only import states used by this skill, with an unambiguous binding."""
        needed = {key for kind, key in typed_skill_references(skill) if kind == "state"}
        if not needed:
            return True
        existing = {item.state_id: item for item in self.draft.typed_states or []}
        if existing and self.draft.typed_states_binding_fingerprint != authoring_states_binding_fingerprint(self.draft):
            return False
        definitions = [item for item in source.typed_states or [] if item.state_id in needed]
        if definitions and source.typed_states_binding_fingerprint != authoring_states_binding_fingerprint(source):
            return False
        for item in definitions:
            if item.state_id in existing and existing[item.state_id] != item:
                return False
        additions = [item for item in definitions if item.state_id not in existing]
        if needed - set(existing) != {item.state_id for item in additions}:
            return False
        if additions:
            readable = extract_authoring_draft(
                {"states": [item.model_dump(mode="json") for item in additions]}, self.draft.run_id,
            ).states
            if any(text in self.draft.states for text in readable) or len(self.draft.states) + len(readable) > 24:
                return False
            self.draft.states.extend(readable)
            self.draft = bind_authoring_typed_states(self.draft, [*existing.values(), *additions])
            self.filled.extend(f"关联状态 · {item.name}" for item in additions)
        return True

    def add_skill(self, slot: str, source: CombatAuthoringDraftV1) -> None:
        path = f"skills.{slot}"
        if not self.wants(path) or slot not in source.skills or (slot == "r" and self.draft.r_status == "NO_SKILL"):
            return
        original = self.draft.skills.get(slot, AuthoringDraftSkill())
        proposal = source.skills[slot]
        skill = original.model_copy(deep=True)
        label = COMBAT_SKILLKIT_SLOT_LABELS[slot]
        whole = self.path in (None, path)
        fields = []
        for key, title in (("name", "名称"), ("description", "说明"), ("trigger", "触发条件")):
            if not whole and self.path != f"{path}.{key}":
                continue
            if not getattr(skill, key).strip() and getattr(proposal, key).strip():
                setattr(skill, key, getattr(proposal, key))
                fields.append(title)
        if (whole or self.path == path + ".actions") and not original.actions and proposal.actions:
            if (original.typed_mechanic is None and authoring_skill_mechanic_status(proposal) == "CURRENT"
                    and skill.trigger == proposal.trigger
                    and (not original.required_numeric_fields or original.required_numeric_fields == proposal.required_numeric_fields)
                    and self._attach_states(proposal, source)):
                skill.actions = list(proposal.actions)
                skill.required_numeric_fields = list(proposal.required_numeric_fields)
                skill = bind_authoring_skill_mechanic(skill, proposal.typed_mechanic)
                fields.append("动作")
            else:
                self.skip(f"{label}的动作或状态与当前草稿不一致，未替换机制。")
        if fields:
            self.draft.skills[slot] = skill
            if slot == "r" and skill.actions:
                self.draft.r_status = "DEFINED"
            self.filled.append(f"{label} · " + "、".join(fields))

    def add_text(self, slot: str, raw: Mapping[str, Any]) -> None:
        """A broken action never authorizes executable content or prevents recovery of prose."""
        text = {}
        for key, length in (("name", 120), ("description", 4000), ("trigger", 1000)):
            value = raw.get(key)
            if isinstance(value, str) and value.strip() and len(value) <= length:
                text[key] = value
        source = CombatAuthoringDraftV1(run_id=self.draft.run_id, skills={slot: AuthoringDraftSkill(**text)})
        self.add_skill(slot, source)

    def add_scaling(self, source: CombatAuthoringDraftV1) -> None:
        """A receipt-scaled action needs its explicit coefficient and its version together."""
        program = source.typed_mechanic_program
        if (not program or self.draft.typed_mechanic_program or program.rules or program.states
                or authoring_mechanic_program_status(source) != "CURRENT"):
            return
        if program.dynamic_resource_scaling_version != "dynamic_resource_scaling_v1":
            return
        parameters = set()
        dynamic_damage = False
        for slot, skill in self.draft.skills.items():
            if self.path not in (None, f"skills.{slot}", f"skills.{slot}.actions"):
                continue
            if (not skill.typed_mechanic or slot not in source.skills
                    or authoring_skill_mechanic_status(skill) != "CURRENT"
                    or skill.typed_mechanic != source.skills[slot].typed_mechanic):
                continue
            for group in (skill.typed_mechanic, *skill.typed_mechanic.modes):
                for action in group.actions:
                    scaling = getattr(action, "dynamic_scaling", None)
                    if scaling is not None:
                        dynamic_damage = True
                        parameters.add(scaling.coefficient_parameter_id)
                    if getattr(action, "minimum_spent_parameter_id", None):
                        parameters.add(action.minimum_spent_parameter_id)
        if dynamic_damage and parameters == {item.parameter_id for item in program.parameters}:
            # Never transplant executable rules from an older kit onto edited skills.
            self.draft = bind_authoring_mechanic_program(self.draft, program)
            self.filled.append("动态资源结算参数")

    def add_values(self, source: CombatAuthoringDraftV1, *, kit_values: bool = False) -> None:
        """Cross a Kit-to-Draft boundary only after comparing both typed target catalogs."""
        if not self.wants("numeric.values") or not source.numeric or not source.numeric.values:
            return
        catalog = build_authoring_numeric_catalog(self.draft)
        source_targets = build_authoring_numeric_catalog(source).targets
        numeric = self.draft.numeric or CombatAuthoringNumericIRV1()
        values = list(numeric.values)
        count = 0
        for entry in source.numeric.values:
            key = entry.target_id
            if not key or key not in source_targets:
                continue
            target = catalog.targets.get(key)
            if self.path not in (None, "numeric.values"):
                group = f"{target.get('skill_slot')}.{target.get('kind')}" if target else None
                requested = self.path.removeprefix("numeric.values.").removesuffix(".level_values")
                if requested not in {key, entry.authoring_id, group}:
                    continue
            if not target or target["source_fingerprint"] != source_targets[key]["source_fingerprint"]:
                self.skip("部分数值的动作或状态来源已变化，未套用原倍率。")
                continue
            # Kit entries carry a kit-wide fingerprint, checked at source load.
            if kit_values:
                entry = entry.model_copy(update={"target_fingerprint": target["source_fingerprint"]})
            resolved, errors = catalog.resolve(CombatAuthoringNumericIRV1(values=[entry]))
            if errors:
                self.skip("部分数值与当前单位或作用目标不一致，保留原值。")
                continue
            item = resolved.values[0]
            existing = next((old for old in values if old.authoring_id == item.authoring_id or old.target_id == key), None)
            if existing:
                if (existing.target_id == key and existing.value == item.value and existing.unit == item.unit
                        and not existing.level_values and existing.level_12 is None and existing.level_15 is None
                        and existing.target_fingerprint == item.target_fingerprint and item.level_values):
                    values[values.index(existing)] = existing.model_copy(update={
                        "level_values": item.level_values, "level_12": item.level_12, "level_15": item.level_15,
                    })
                    count += 1
                continue
            if len(values) == 80:
                self.skip("草稿已达数值条目上限。")
                break
            values.append(item)
            count += 1
        if count:
            self.draft.numeric = numeric.model_copy(update={"values": values})
            self.filled.append(f"数值与成长 · {count} 项")

    def add_constellations(self, source: CombatAuthoringDraftV1, merge: Any) -> None:
        """Merge each constellation separately so one bad modifier never discards the rest."""
        if not source.numeric:
            return
        for item in source.numeric.constellations:
            prefix = f"numeric.constellations[{int(item.id[1]) - 1}]"
            if not self.wants(prefix):
                continue
            if (item.q_mode_overrides or item.target_reassignment_on_invalidation or item.axis_followup
                    or item.mechanic_modifiers or item.numeric_target_modifiers):
                self.skip(f"{item.id} 关联其他机制，只提取名称和效果说明。")
            selected = {"id": item.id}
            for key in ("name", "effect"):
                if self.path in (None, prefix, prefix + "." + key):
                    selected[key] = getattr(item, key)
            existing = self.draft.numeric.constellations if self.draft.numeric else []
            saved = next((old for old in existing if old.id == item.id), None)
            if not any(selected.get(key) and not (saved and getattr(saved, key).strip()) for key in ("name", "effect")):
                continue
            try:
                updated, changes = merge(self.draft, {"numeric": {"constellations": [selected]}}, target_id=item.id)
            except ValueError:
                self.skip(f"{item.id} 的名称或等级规则有冲突，已保留待处理。")
                continue
            if changes:
                updated_item = next(row for row in updated.numeric.constellations if row.id == item.id)
                if saved and saved.effect.strip() and saved.effect != updated_item.effect:
                    self.skip(f"{item.id} 已有效果与固定规则不一致，未覆盖。")
                    continue
                self.draft = updated
                self.filled.append(f"{item.id} 命座")


def reviewed_skill_text(markdown: str) -> dict[str, dict[str, str]]:
    """Read explicit labels and exact prose only. Do not turn narrative into engine rules."""
    sections: dict[str, list[str]] = {}
    duplicate = set()
    by_name = {key: slot for slot, key in _SKILL_SECTION_BY_SLOT.items()}
    current = None
    for line in markdown.splitlines():
        heading = _HEADING.fullmatch(normalize("NFKC", line))
        if heading and len(heading[1]) <= 2:
            current = by_name.get(_section_key(heading[2])) if heading[1] == "##" else None
            if current in sections:
                duplicate.add(current)
            if current:
                sections[current] = []
        elif current:
            sections[current].append(line)
    result = {}
    for slot, lines in sections.items():
        if slot in duplicate:
            continue
        body = "\n".join(lines).strip()
        if not body:
            continue
        title = re.match(r"^\*\*([^*\n]{1,120})\*\*", body)
        fields = {}
        if title and title[1].strip("：: ") not in {"技能名称", "名称", "描述", "触发", "触发条件", "前置资格"}:
            fields["name"] = title[1].strip()
            body = body[title.end():].lstrip("：: \n")
        for label, value in re.findall(r"(?m)^\s*[-* ]*(技能名称|名称|触发条件|触发|技能描述|说明|描述)[ *：:]+([^\n]+)", body):
            key = "name" if "名称" in label else "trigger" if "触发" in label else "description"
            fields.setdefault(key, value.strip())
        if body:
            fields.setdefault("description", body)
        result[slot] = fields
    return result


def reviewed_constellations(markdown: str) -> list[AuthoringConstellation]:
    """Extract only uniquely titled levels in the approved constellation section."""
    rows: dict[str, list[tuple[str, list[str]]]] = {}
    in_section = False
    lines = None
    for line in markdown.splitlines():
        heading = _HEADING.fullmatch(line)
        if not heading:
            if lines is not None:
                lines.append(line)
            continue
        lines = None
        if len(heading[1]) <= 2:
            in_section = heading[1] == "##" and _section_key(normalize("NFKC", heading[2])) == "命座"
        elif in_section and heading[1] == "###":
            title = heading[2].strip("* ")
            match = _CONSTELLATION_HEADING.match(title)
            if match:
                name = title[match.end():].strip(" ：:｜|.、*·")
                lines = []
                rows.setdefault(match[1].upper(), []).append((name, lines))
    result = []
    for key, entries in rows.items():
        if len(entries) != 1:
            continue
        name, lines = entries[0]
        effect = "\n".join(lines).strip()
        if name and len(name) <= 120 and effect and len(effect) <= 2000:
            result.append(AuthoringConstellation(id=key, name=name, effect=effect))
    return result
