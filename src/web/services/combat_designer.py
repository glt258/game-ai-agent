"""Application services for the whole-character Combat Designer V2."""

from __future__ import annotations

import copy
import hashlib
import json
import math
import os
import re
import sqlite3
import unicodedata
from collections.abc import Callable, Mapping
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from threading import BoundedSemaphore
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

from pydantic import TypeAdapter, ValidationError

from agents.errors import (
    ModelAuthenticationError,
    ModelConfigurationError,
    ModelContextLimitError,
    ModelError,
    ModelMalformedResponseError,
    ModelOutputTruncatedError,
    ModelProviderError,
    ModelRateLimitError,
    ModelRefusalError,
    ModelTimeoutError,
    ModelUnavailableError,
)
from agents.model_factory import character_model_from_environment
from agents.models import (
    AgentPrompt,
    ConversationMessage,
    ModelInvocationAudit,
    NpcCharacterView,
    NpcRuntimeView,
)
from agents.reliability import default_invocation_context
from character_intelligence.combat_mechanic_decisions import (
    active_decision_rules,
    apply_decision,
    bind_accepted_sources,
    build_decision_candidates,
    revise_decision,
)
from character_intelligence.combat_numeric_explanations import build_authoring_numeric_explanations
from character_intelligence.combat_numeric_references import (
    NumericReferenceCatalog,
    build_authoring_numeric_catalog,
    merge_reference_repair,
)
from character_intelligence.combat_skillkit_creative_ir import (
    COMBAT_AUTHORING_NAME_IR_V1,
    COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2,
    COMBAT_AUTHORING_SKILL_INTENT_IR_V1,
    COMBAT_SKILLKIT_AUTHORING_IR_V1,
    COMBAT_SKILLKIT_CONCEPT_IR_V2,
    COMBAT_SKILLKIT_ELEMENT_LABELS,
    COMBAT_SKILLKIT_ELEMENTS,
    COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
    COMBAT_SKILLKIT_NUMERIC_IR_V2,
    COMBAT_SKILLKIT_PROFESSION_LABELS,
    COMBAT_SKILLKIT_PROFESSIONS,
    COMBAT_SKILLKIT_ROLE_LABELS,
    COMBAT_SKILLKIT_SKILL_IR_V2,
    COMPACT_OUTPUT_CHARACTER_BUDGETS,
    COMPACT_OUTPUT_TOKEN_BUDGETS,
    MACHINE_EVENT_TO_SKILL_TIMING_INTENT,
    MAX_SKILL_LEVEL,
    OPTIONAL_R_EVENT_LOWERING,
    CombatAuthoringDraftV1,
    CombatAuthoringFinalizationV1,
    CombatAuthoringNameCandidateV1,
    CombatAuthoringNameIRV1,
    CombatAuthoringNameItemV1,
    CombatAuthoringNumericIRV1,
    CombatAuthoringNumericProposalIRV2,
    CombatAuthoringSkillIntentIRV1,
    CombatAuthoringSkillIRV1,
    CombatSkillKitAuthoringIRV1,
    authoring_numeric_ir_to_skillkit_numeric_ir_v2,
    CombatSkillKitConceptIRV1,
    CombatSkillKitConceptIRV2,
    CombatSkillKitMechanicIntentIRV1,
    CombatSkillKitMechanicIRV1,
    CombatSkillKitMechanicIRV2,
    CombatSkillKitNumericIRV1,
    CombatSkillKitNumericIRV2,
    CreativeIRValidationError,
    ResourceSpendActionIRV2,
    SkillActionIRV2,
    SkillMechanicIRV2,
    StateMechanicIRV2,
    _optional_r_runtime_state_creator,
    authoring_mechanic_program_status,
    authoring_skill_mechanic_status,
    authoring_states_binding_fingerprint,
    authoring_to_mechanics,
    bind_authoring_mechanic_program,
    bind_authoring_skill_mechanic,
    bind_authoring_typed_states,
    build_numeric_targets,
    compile_authoring_skill_intent,
    compile_creative_ir_to_skillkit_v2,
    compile_reactive_damage_mechanic_program,
    compile_skillkit_mechanic_intent,
    concept_ir_from_payload,
    conditioned_damage_runtime_contract,
    constellation_mechanic_binding_fingerprint,
    constellation_mechanic_status,
    expand_authoring_numeric_curve,
    extract_authoring_draft,
    mechanics_ir_from_payload,
    normalize_numeric_ir_response,
    normalize_stage_b_response_v2,
    numeric_ir_from_payload,
    stage_b_mechanic_contract,
    stage_b_mechanic_intent_contract,
    validate_mechanics_against_concept,
    validate_numeric_ir_v2,
    validate_stage_b_skill_slots,
)
from character_intelligence.combat_skillkit_v2 import (
    ALL_SKILL_SLOTS,
    COMBAT_SKILLKIT_V2,
    CONSTELLATION_3_FIXED_EFFECT_WITH_R,
    CONSTELLATION_3_FIXED_EFFECT_WITHOUT_R,
    CONSTELLATION_3_SKILL_LEVEL_BONUS,
    CONSTELLATION_3_SKILL_SLOTS_WITH_R,
    CONSTELLATION_3_SKILL_SLOTS_WITHOUT_R,
    REQUIRED_SKILL_SLOTS,
    CombatSkillKitAuthoringSourceV1,
    CombatSkillKitV2,
    CombatSkillV2,
)
from character_intelligence.naming_design import (
    NamingIntent,
    naming_candidate_diagnostics,
    naming_generation_guidance,
)
from combat_semantics.mechanic_interpreter import (
    MechanicProgramExecutionError,
    interpret_mechanic_program,
)
from combat_semantics.mechanic_ir import (
    MechanicEventV1,
    MechanicFeatureBindingV1,
    MechanicProgramProposalV1,
    MechanicRuleV1,
    mechanic_condition_allowed_fields,
    mechanic_condition_required_fields,
    mechanic_operation_allowed_fields,
    mechanic_operation_required_fields,
)
from combat_semantics.mechanic_verification import (
    MechanicExpectationV1,
    content_digest as mechanic_content_digest,
    scenario_evidence,
    verify_mechanism,
)
from persistence import PersistenceUnitOfWork
from persistence.errors import (
    PersistenceRecordNotFoundError,
    PersistenceWriteConflictError,
)

from ..errors import WebApplicationError, model_invocations_from_error
from .character_profile_documents import LocalCharacterProfileGuide, profile_text_relevance
from .combat_world import CombatWorldError, LocalCombatWorldAdapter
from .llm_provider_settings import LLMProviderSettingsError
from .stage_response_artifacts import (
    StageResponseArtifactError,
    StageResponseArtifactStore,
)

_KNOWN_PROFESSIONS = frozenset(COMBAT_SKILLKIT_PROFESSIONS)
_KNOWN_ELEMENTS = frozenset(COMBAT_SKILLKIT_ELEMENTS)
_TEAM_ROLE_VALUES = frozenset(COMBAT_SKILLKIT_ROLE_LABELS)
_TEAM_ROLE_ALIASES = {"axis_support": "support"}
_SAFE_CHARACTER_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,99}$")
_SKILL_SLOT_LABELS = {
    "basic_attack": "普通攻击",
    "passive": "被动",
    "e": "E",
    "q": "Q",
    "support": "Support",
}
_MAX_BRIEF_CHARACTERS = 12_000
_MAX_COMPACT_CONTEXT_BYTES = 16_000
_MAX_COMPACT_CONTEXT_SECTION_BYTES = 3_000
_CONTEXT_BUDGET_METADATA_KEY = "_combat_designer_context_budget"
_PROFILE_CONTEXT_METADATA_KEY = "_combat_designer_profile_version"
_PRIVATE_PROFILE_DOCUMENT_KEY = "_combat_designer_private_profile_document"
_SCENARIO_MECHANIC_EVENT_TYPES = frozenset({
    "resource_changed",
    "state_changed",
    "object_invalidated",
})
_ACTIVE_GENERATION_WORKERS = 2
_STAGED_PIPELINE_VERSION = 4
_AUTO_REPAIR_PIPELINE_VERSION = 4
_STAGED_PROVIDER_PHASES = frozenset({
    "core_concept",
    "skill_mechanics",
    "numeric_constellations",
})
_MAX_PROVIDER_CALLS_PER_RUN = 6
_MAX_PROVIDER_CALLS_PER_STAGE = 2
_SKILL_NAME_POLICY_VERSION = "skill-name-no-segments/1"
_SKILL_NAME_HARD_RULE = "SKILL_NAME_SEGMENTED_STRUCTURE"
_CONSTELLATION_NAME_POLICY_VERSION = "constellation-name-no-segments/1"
_CONSTELLATION_NAME_HARD_INSTRUCTION = (
    "命座名称硬规则：禁止用中点、间隔号、短横线、斜杠、冒号、竖线、下划线或类似分隔符，"
    "把两个词组拼接成 A·B 式名称，也不能改用 A-B、A/B 等形式规避。"
    "不要机械拼接性格词和机制词；允许自然长度、口语、文学意象、幽默和外语名称。"
)
_SKILL_NAME_HARD_INSTRUCTION = (
    "硬性禁止：技能名称不得使用中点、间隔号或类似分隔符拼接两个词组，"
    "包括 ·、•、・、･、∙、⋅、‧；不得以连字符、斜线、冒号、竖线、下划线等变体绕过（如 A-B、A/B、A：B）。"
    "不要使用性格关键词+技能机制关键词的固定公式。请重新构思自然名称，不能只删除或替换分隔符。"
    "允许自然长度、口语、意象、幽默和合适的外文，不要求四字，不要求逐字解释机制。"
)
_PRODUCT_WORKBENCH_SCOPE = "product_workbench_vnext"
_CANON_CONTEXT_KEYS = (
    "summary",
    "identity",
    "basic_profile",
    "weapon_design",
    "personality",
    "life",
    "ability",
    "gameplay",
    "social_identity",
    "combat_context",
    "agent_profile",
    "narrative",
    "relationships",
    "interests",
    "speech_style",
    "communication_style",
    "emotional_expression",
    "aesthetic",
    "canon_constraints",
    "character_hook",
    "motivation",
    "history",
    "official_contact",
    "office_entry",
)


def _authoring_numeric_proposal_is_applied(audit: Mapping[str, Any], draft_payload: Mapping[str, Any]) -> bool:
    """Mark only proposals whose requested numeric content reached this draft."""

    proposal = audit.get("proposal_payload")
    numeric = draft_payload.get("numeric")
    if not isinstance(proposal, Mapping) or not isinstance(numeric, Mapping):
        return False

    proposed_values = proposal.get("values")
    proposed_constellations = proposal.get("constellations")
    saved_values = numeric.get("values")
    saved_constellations = numeric.get("constellations")
    if not isinstance(proposed_values, list) or not isinstance(proposed_constellations, list):
        return False
    if not isinstance(saved_values, list) or not isinstance(saved_constellations, list):
        return False

    if audit.get("completion_only") is True:
        return (
            bool(saved_values)
            and all(
                isinstance(item, Mapping)
                and isinstance(item.get("level_values"), list)
                and len(item["level_values"]) == MAX_SKILL_LEVEL
                for item in saved_values
            )
            and {item.get("id") for item in saved_constellations if isinstance(item, Mapping)}
            == {f"C{index}" for index in range(1, 7)}
        )

    saved_by_id = {
        item.get("authoring_id"): item
        for item in saved_values
        if isinstance(item, Mapping) and isinstance(item.get("authoring_id"), str)
    }
    saved_constellations_by_id = {
        item.get("id"): item
        for item in saved_constellations
        if isinstance(item, Mapping) and isinstance(item.get("id"), str)
    }

    def value_matches(item: Any) -> bool:
        if not isinstance(item, Mapping):
            return False
        saved = saved_by_id.get(item.get("authoring_id"))
        if not isinstance(saved, Mapping):
            return False
        for key in ("value", "unit", "level_12", "level_15"):
            if item.get(key) is not None and item.get(key) != saved.get(key):
                return False
        levels = item.get("level_values")
        return not levels or saved.get("level_values") == levels

    def constellation_matches(item: Any) -> bool:
        if not isinstance(item, Mapping):
            return False
        if _authoring_constellation_rule_issues(
            item,
            include_r=draft_payload.get("r_status") == "DEFINED",
        ):
            return False
        saved = saved_constellations_by_id.get(item.get("id"))
        return isinstance(saved, Mapping) and all(
            item.get(key) == saved.get(key)
            for key in ("name", "effect")
            if item.get(key) is not None
        )

    if audit.get("target_authoring_id") is not None:
        proposed_values = [item for item in proposed_values if isinstance(item, Mapping) and item.get("authoring_id") == audit.get("target_authoring_id")]
        proposed_constellations = []
    elif audit.get("target_constellation_id") is not None:
        proposed_constellations = [item for item in proposed_constellations if isinstance(item, Mapping) and item.get("id") == audit.get("target_constellation_id")]
        proposed_values = []

    return (
        bool(proposed_values or proposed_constellations)
        and all(value_matches(item) for item in proposed_values)
        and all(constellation_matches(item) for item in proposed_constellations)
    )


def _authoring_c3_rule_values(include_r: bool) -> tuple[str, list[str]]:
    """Return the deterministic player text and eligible slots for C3."""

    effect = (
        CONSTELLATION_3_FIXED_EFFECT_WITH_R
        if include_r
        else CONSTELLATION_3_FIXED_EFFECT_WITHOUT_R
    )
    skill_slots = (
        CONSTELLATION_3_SKILL_SLOTS_WITH_R
        if include_r
        else CONSTELLATION_3_SKILL_SLOTS_WITHOUT_R
    )
    return effect, list(skill_slots)


def _authoring_c3_effect_complies(effect: Any, *, include_r: bool = False) -> bool:
    """Accept only the deterministic C3 effect assembled for this role's R status."""

    expected_effect, _ = _authoring_c3_rule_values(include_r)
    return isinstance(effect, str) and effect.strip() == expected_effect


def _authoring_constellation_rule_issues(
    item: Any,
    *,
    include_r: bool = False,
) -> list[dict[str, str]]:
    """Report fixed progression-rule violations without discarding a proposal."""

    if hasattr(item, "model_dump"):
        item = item.model_dump(mode="json")
    if not isinstance(item, Mapping):
        return []
    constellation_id = item.get("id")
    if not isinstance(constellation_id, str):
        return []
    try:
        index = int(constellation_id.removeprefix("C")) - 1
    except ValueError:
        return []
    if not 0 <= index < 6:
        return []

    progression = item.get("progression_modifiers")
    progression = progression if isinstance(progression, Mapping) else {}
    issues: list[dict[str, str]] = []
    field_prefix = f"numeric.constellations[{index}]"
    if constellation_id == "C3":
        expected_effect, expected_slots = _authoring_c3_rule_values(include_r)
        skill_bonus = progression.get("skill_level_bonus")
        effect_complies = _authoring_c3_effect_complies(
            item.get("effect"), include_r=include_r
        )
        legacy_rule_can_be_assembled = item.get("progression_modifiers") is None and effect_complies
        expected_progression = {
            "skill_level_bonus": CONSTELLATION_3_SKILL_LEVEL_BONUS,
            "skill_slots": expected_slots,
        }
        if not legacy_rule_can_be_assembled and (
            type(skill_bonus) is not int
            or progression != expected_progression
        ):
            issues.append({
                "code": "C3_FIXED_LEVEL_RULE_MISSING",
                "field_path": f"{field_prefix}.progression_modifiers",
                "message": "C3 必须保留程序定义的 +3 目标技能列表，不能改成其他主要机制。",
                "suggestion": f"固定目标槽位：{', '.join(expected_slots)}。",
            })
        effect = item.get("effect")
        if isinstance(effect, str) and effect.strip() and not effect_complies:
            issues.append({
                "code": "C3_FIXED_EFFECT_MISMATCH",
                "field_path": f"{field_prefix}.effect",
                "message": f"C3 效果必须来自程序规则：{expected_effect}",
                "suggestion": "由程序重建 C3 效果，保留 AI 提供的名称。",
            })
    elif "skill_level_bonus" in progression or "skill_slots" in progression:
        issues.append({
            "code": "SKILL_LEVEL_RULE_OUTSIDE_C3",
            "field_path": f"{field_prefix}.progression_modifiers",
            "message": f"技能等级提升固定属于 C3，{constellation_id} 不能承载该规则。",
            "suggestion": "移除此命座的技能等级修饰；项目没有固定 C5 技能等级提升规则。",
        })
    return issues


def _authoring_constellation_with_fixed_structure(item: Any, *, include_r: bool) -> Any:
    """Replace any AI C3 effect with the configured deterministic rule."""

    if getattr(item, "id", None) != "C3":
        return item
    effect, skill_slots = _authoring_c3_rule_values(include_r)
    return item.model_copy(update={
        "effect": effect,
        "progression_modifiers": {
            "skill_level_bonus": CONSTELLATION_3_SKILL_LEVEL_BONUS,
            "skill_slots": skill_slots,
        },
    })


def _authoring_numeric_with_fixed_constellation_structure(
    numeric: Any,
    *,
    include_r: bool,
) -> Any:
    """Assemble C3 structure without changing the player-facing proposal text."""

    if not hasattr(numeric, "constellations"):
        return numeric
    return numeric.model_copy(update={
        "constellations": [
            _authoring_constellation_with_fixed_structure(item, include_r=include_r)
            for item in numeric.constellations
        ],
    })


def _authoring_constellation_context_draft(
    draft_payload: Mapping[str, Any],
    *,
    target_constellation_id: str | None,
    redesign_existing: bool,
    completion_only: bool,
    proposal_constellation: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Send current skills and only the constellation scope the user requested."""

    draft = copy.deepcopy(dict(draft_payload))
    if completion_only:
        # Completed items are an explicit preservation boundary for continuation.
        return draft
    if not redesign_existing and target_constellation_id is None:
        return draft

    prefix = target_constellation_id.lower() + "_" if target_constellation_id else None
    constellation_prefixes = tuple(f"c{index}_" for index in range(1, 7))
    numeric = draft.get("numeric")
    values = numeric.get("values", []) if isinstance(numeric, Mapping) else []
    scoped_values = [
        copy.deepcopy(item)
        for item in values
        if isinstance(item, Mapping)
        and isinstance(item.get("authoring_id"), str)
        and (
            item["authoring_id"].startswith(prefix)
            if prefix is not None
            else not item["authoring_id"].startswith(constellation_prefixes)
        )
    ]
    current_constellations = (
        numeric.get("constellations", []) if isinstance(numeric, Mapping) else []
    )
    scoped_constellations = [
        copy.deepcopy(item)
        for item in current_constellations
        if isinstance(item, Mapping)
        and (target_constellation_id is None or item.get("id") == target_constellation_id)
    ]
    if (
        proposal_constellation is not None
        and proposal_constellation.get("id") == target_constellation_id
    ):
        scoped_constellations = [copy.deepcopy(dict(proposal_constellation))]

    legacy = draft.get("stage_c_proposal")
    if isinstance(legacy, Mapping):
        legacy_items = legacy.get("constellations", [])
        scoped_legacy_items = [
            copy.deepcopy(item)
            for item in legacy_items
            if isinstance(item, Mapping)
            and (target_constellation_id is None or item.get("id") == target_constellation_id)
        ]
    else:
        scoped_legacy_items = []

    if redesign_existing:
        # A full redesign uses the saved skills and user brief as its basis.
        # Old AI concepts, notes, rotations, C-specific values and Stage C
        # output remain in persistence/audit for comparison, not in this prompt.
        curated = {
            key: copy.deepcopy(draft[key])
            for key in (
                "character_name", "creative_brief", "combat_identity", "skills",
                "states", "r_status", "standard_growth_curve", "skill_growth_curves",
            )
            if key in draft
        }
        curated["numeric"] = {
            "schema_version": "combat_authoring_numeric_ir_v1",
            "values": scoped_values,
            "constellations": [],
            "rotations": [],
        }
        return curated

    # A single-item edit keeps that item and the current skill context, while
    # omitting unrelated C1–C6 prose from both current and legacy snapshots.
    numeric_copy = copy.deepcopy(dict(numeric)) if isinstance(numeric, Mapping) else {
        "schema_version": "combat_authoring_numeric_ir_v1",
        "values": [],
        "constellations": [],
        "rotations": [],
    }
    numeric_copy["values"] = scoped_values
    numeric_copy["constellations"] = scoped_constellations
    numeric_copy["rotations"] = []
    draft["numeric"] = numeric_copy
    draft["stage_c_proposal"] = (
        {"constellations": scoped_legacy_items}
        if scoped_legacy_items
        else None
    )
    draft.pop("core_concept", None)
    draft.pop("mechanism_notes", None)
    return draft


def _pending_constellation_proposal_candidate(
    audits: Any,
    attempt_id: str,
    target_id: str,
) -> tuple[Mapping[str, Any], CombatAuthoringNumericIRV1, Any] | None:
    """Resolve one unresolved C item from an existing persisted proposal audit."""

    if not isinstance(audits, list):
        return None
    audit = next(
        (
            item for item in audits
            if isinstance(item, Mapping) and item.get("attempt_id") == attempt_id
        ),
        None,
    )
    if (
        audit is None
        or audit.get("stage") != "authoring_numeric"
        or audit.get("candidate_parent_attempt_id") is not None
        or audit.get("proposal_scope") not in {"constellations", "all"}
        or audit.get("attempt_state") != "COMPLETED"
        or audit.get("outcome") != "SUCCEEDED"
        or audit.get("proposal_rejected") is True
        or audit.get("proposal_resolved") is True
        or not isinstance(audit.get("proposal_payload"), Mapping)
    ):
        return None
    try:
        proposal = CombatAuthoringNumericIRV1.model_validate(audit["proposal_payload"])
    except ValidationError:
        return None
    item = next((item for item in proposal.constellations if item.id == target_id), None)
    if item is None:
        return None
    resolutions = audit.get("constellation_resolutions")
    if isinstance(resolutions, Mapping) and resolutions.get(target_id) in {
        "APPLIED", "KEPT_CURRENT", "REJECTED",
    }:
        return None
    return audit, proposal, item


def _authoring_numeric_curve_is_complete(entry: Any) -> bool:
    """Require all 15 values for any declared or standard-expanded growth curve."""

    level_12 = getattr(entry, "level_12", None)
    level_15 = getattr(entry, "level_15", None)
    level_values = getattr(entry, "level_values", None)
    if (level_12 is None) != (level_15 is None):
        return False
    if level_12 is not None:
        return isinstance(level_values, list) and len(level_values) == MAX_SKILL_LEVEL
    return not level_values or (
        isinstance(level_values, list) and len(level_values) == MAX_SKILL_LEVEL
    )


class _AuthoringNumericProposalError(ValueError):
    """A safe, product-facing rejection for a structurally readable number plan."""

    def __init__(self, reason_code: str, user_message: str, *, details: Mapping[str, Any] | None = None):
        super().__init__(user_message)
        self.reason_code = reason_code
        self.user_message = user_message
        self.safe_details = dict(details or {})


def _authoring_numeric_coverage_issues(
    draft: CombatAuthoringDraftV1,
    *,
    proposed_numeric: CombatAuthoringNumericIRV1 | None = None,
    reference_catalog: NumericReferenceCatalog | None = None,
    include_definition_gaps: bool = True,
) -> list[dict[str, str]]:
    """Check exact targets, fixed facts and source identities with the shared catalog."""
    catalog = reference_catalog or build_authoring_numeric_catalog(draft)
    values = {entry.authoring_id: entry for entry in (draft.numeric.values if draft.numeric else [])}
    if proposed_numeric is not None:
        values.update({entry.authoring_id: entry for entry in proposed_numeric.values})
    resolved, errors = catalog.resolve(CombatAuthoringNumericIRV1(values=list(values.values())))
    issues = [{"field_path": f"numeric.{error['field_path']}", "rule_code": error["rule_code"],
               "message": f"参数 {error['authoring_id']} 的目标、来源或单位不再合法。"} for error in errors]
    valid = {entry.target_id: entry for entry in resolved.values if entry.target_id and entry.authoring_id not in {error["authoring_id"] for error in errors}}
    missing_actions: dict[tuple[str, str], int] = {}
    for key, target in catalog.targets.items():
        if not target.get("eligible", True) or not target.get("required") or target.get("fixed_value") is not None:
            continue
        if key not in valid:
            kind, slot = target["kind"], target.get("skill_slot")
            if slot and kind in {"damage", "heal", "shield", "resource_gain", "resource_spend"}:
                missing_actions[(slot, kind)] = missing_actions.get((slot, kind), 0) + 1
            else:
                rule = "NUMERIC_DECLARED_FIELD_REQUIRED" if kind == "skill_field" else "NUMERIC_RESOURCE_CAP_REQUIRED" if kind == "resource_cap" else "NUMERIC_STATE_DURATION_REQUIRED" if kind == "state_duration" else "NUMERIC_MECHANIC_COVERAGE_REQUIRED"
                issues.append({"field_path": f"numeric.values.{key}", "rule_code": rule,
                               "message": f"数值目标尚未覆盖：{target['purpose']}（{key}）。"})
        elif target["growth_policy"] == "REQUIRED" and len(valid[key].level_values) != MAX_SKILL_LEVEL:
            issues.append({"field_path": f"numeric.values.{key}.level_values", "rule_code": "NUMERIC_GROWTH_COVERAGE_REQUIRED",
                           "message": f"目标 {key} 需要完整等级 1–15 成长。"})
    for (slot, kind), count in missing_actions.items():
        issues.append({"field_path": f"numeric.values.{slot}.{kind}", "rule_code": "NUMERIC_MECHANIC_COVERAGE_REQUIRED",
                       "message": f"{draft.skills[slot].name or slot} 尚有 {count} 个明确的 {kind} 数值作用点未覆盖。"})
    if include_definition_gaps:
        for gap in catalog.gaps:
            if gap.get("blocking_numeric"):
                issues.append({"field_path": gap["field_path"], "rule_code": "NUMERIC_TARGET_DEFINITION_REQUIRED", "message": gap["message"]})
    return issues


def _authoring_numeric_coverage_contract(draft: CombatAuthoringDraftV1, catalog: NumericReferenceCatalog | None = None) -> dict[str, Any]:
    """Prompt coverage is the same target set used for recovery and acceptance."""
    catalog = catalog or build_authoring_numeric_catalog(draft)
    return {
        "required_target_ids": [key for key, target in catalog.targets.items()
                                if target.get("eligible", True) and target.get("required") and target.get("fixed_value") is None],
        "fixed_mechanic_values": {key: target["fixed_value"] for key, target in catalog.targets.items() if target.get("fixed_value") is not None},
        "unresolved_definition_count": sum(bool(gap.get("blocking_numeric")) for gap in catalog.gaps),
        "growth_rule": "Only REQUIRED targets need a 1–15 curve. FIXED targets must not acquire level scaling. OPTIONAL targets use only explicitly proposed growth.",
    }


def _numeric_review_validation(draft: CombatAuthoringDraftV1, numeric: CombatAuthoringNumericIRV1, audits: list[Any]) -> tuple[CombatAuthoringNumericIRV1, list[dict[str, Any]], NumericReferenceCatalog]:
    """Use the same strict target/coverage checks for failed review and revalidation.

    A readable response is not an accepted response. Keep every entry, annotate
    problems and leave design changes to the existing draft editing workflow.
    """
    catalog = build_authoring_numeric_catalog(draft, audits)
    not_applicable = {rule['parameter_id'] for rule in active_decision_rules(draft, audits) if rule['kind'] == 'not_applicable_fixed_cost'}
    active = numeric.model_copy(update={'values': [entry for entry in numeric.values if entry.authoring_id not in not_applicable]})
    bound_active, errors = catalog.resolve(active)
    resolved_by_id = {entry.authoring_id: entry for entry in bound_active.values}
    bound = numeric.model_copy(update={'values': [resolved_by_id.get(entry.authoring_id, entry) for entry in numeric.values]})
    entries = {entry.authoring_id: entry for entry in numeric.values}
    def readable_message(issue: Mapping[str, Any]) -> str:
        path = issue.get('source_path') or issue['field_path']
        gap = next((gap for gap in catalog.gaps if gap['field_path'] == path), issue)
        if gap.get('rule_code') == 'RESOURCE_DIRECTION_CONFLICT':
            target_id = issue.get('target_id') or gap.get('target_id')
            action = next((obj for obj in catalog.objects
                           if obj.get('type') == 'action' and obj.get('id') == target_id), {})
            resource_id = action.get('reference_id') or gap.get('resource_id')
            resource = next((obj for obj in catalog.objects
                             if obj.get('type') == 'resource'
                             and obj.get('resource_id') == resource_id), {})
            direction = 'gained_by_slots' if action.get('action_kind') == 'resource_gain' else 'spent_by_slots'
            operation = '获取' if direction == 'gained_by_slots' else '消耗'
            allowed = '、'.join(_SKILL_SLOT_LABELS.get(slot, slot) for slot in resource.get(direction, []))
            slot = action.get('skill_slot', '')
            return f"{_SKILL_SLOT_LABELS.get(slot, slot)}设计了{operation}「{resource.get('name', '该资源')}」，但核心玩法只允许{allowed}{operation}；需要确认设计。"
        if gap.get('rule_code') == 'RESOURCE_AS_STATE_IN_SAVED_DESIGN':
            return '此动作把已定义的资源当作状态消费；需要确认使用资源消费，或补齐独立状态的定义与来源。'
        if gap.get('rule_code') == 'STATE_DECLARATION_HAS_NO_STABLE_ID':
            return '这项定时效果尚未明确对应哪项资源或状态，以及它的创建、持续和结束规则。'
        if gap.get('rule_code') == 'RESOURCE_LIFECYCLE_UNSUPPORTED':
            return '该资源已明确选择按时间过期，但当前战斗契约只支持资源获取、消耗和容量；没有可执行的资源过期规则，不能把它当作状态持续时间。'
        return issue['message']
    issues = []
    for error in errors:
        entry = entries[error['authoring_id']]
        issues.append({**error, "message": readable_message(error), "parameter_label": entry.label, "value": str(entry.value),
                       "resolution": "修改单位后重新验证" if error['rule_code'] == 'NUMERIC_TARGET_UNIT_MISMATCH' else "需要设计确认或明确关联",
                       "requires_design_confirmation": error['rule_code'] != 'NUMERIC_TARGET_UNIT_MISMATCH'})
    expanded = catalog.expand(bound_active, draft.standard_growth_curve)
    coverage = _authoring_numeric_coverage_issues(draft, proposed_numeric=expanded, reference_catalog=catalog)
    seen = {issue['field_path'] for issue in issues}
    design_resolutions = {
        'RESOURCE_DIRECTION_CONFLICT': "核对资源获取/消耗槽位授权；保留现有 Stage A 或明确审核修改。",
        'RESOURCE_AS_STATE_IN_SAVED_DESIGN': "明确这是资源消费还是状态消费，并补齐对应的定义和来源。",
        'STATE_DECLARATION_HAS_NO_STABLE_ID': "明确状态 ID、创建来源、作用范围和结束方式。",
        'RESOURCE_LIFECYCLE_UNSUPPORTED': "当前资源契约没有过期消费者；需要改变玩法为不随时间过期，或等待正式支持资源时效后再验证。",
    }
    for issue in coverage:
        if issue['field_path'].removeprefix('numeric.') in seen:
            continue
        gap = next((gap for gap in catalog.gaps if gap['field_path'] == issue['field_path']), None)
        path = issue['field_path']
        skill_match = re.match(r'skills\.([a-z_]+)', path)
        constellation_match = re.search(r'constellations\.(C[1-6])', path)
        if skill_match and skill_match[1] in draft.skills:
            source_label = draft.skills[skill_match[1]].name or skill_match[1]
        elif constellation_match:
            source_label = constellation_match[1]
        else:
            source_label = '状态定义' if path.startswith('states.') else '缺少必需参数'
        resolution = (design_resolutions.get(gap['rule_code'], "确认倍率基准、每层加成公式和成长归属；数值生成不能代替机制设计。")
                      if gap else "补齐该作用点的参数及必要成长后重新验证。")
        issues.append({**issue, "message": readable_message(issue), "parameter_label": source_label, "resolution": resolution,
            "requires_design_confirmation": bool(gap)})
    if not issues:
        expanded_by_id = {entry.authoring_id: entry for entry in expanded.values}
        bound = bound.model_copy(update={'values': [expanded_by_id.get(entry.authoring_id, entry) for entry in bound.values]})
    return bound, issues, catalog


def _numeric_target_repair_validation(
    draft: CombatAuthoringDraftV1,
    numeric: CombatAuthoringNumericIRV1,
    audits: list[Any],
    target_id: str,
) -> tuple[CombatAuthoringNumericIRV1, list[dict[str, Any]], NumericReferenceCatalog]:
    """Validate one scoped repair without treating unrelated missing targets as failures."""
    catalog = build_authoring_numeric_catalog(draft, audits)
    if len(numeric.values) != 1:
        return numeric, [{
            "rule_code": "NUMERIC_REPAIR_SCOPE_INVALID",
            "field_path": "values",
            "message": "局部修复必须只包含一个数值参数；其他提案内容保持不变。",
            "parameter_label": "局部数值修复",
            "resolution": "重新选择单个机制作用点。",
            "requires_design_confirmation": False,
        }], catalog

    entry = numeric.values[0]
    target = catalog.targets.get(target_id)
    if target is None or not target.get("eligible", True):
        return numeric, [{
            "rule_code": "NUMERIC_TARGET_DEFINITION_REQUIRED",
            "field_path": target.get("field_path", target_id) if target else target_id,
            "target_id": target_id,
            "message": "当前机制目录没有可安全数值化的作用点；请先补齐机制定义。",
            "parameter_label": entry.label,
            "resolution": "前往对应技能或机制字段补齐可执行定义后再试。",
            "requires_design_confirmation": True,
        }], catalog

    bound, reference_errors = catalog.resolve(numeric)
    issues = [{
        **error,
        "parameter_label": entry.label,
        "value": str(entry.value),
        "resolution": "修改单位或机制关联后重新验证。",
        "requires_design_confirmation": error["rule_code"] == "NUMERIC_TARGET_DEFINITION_REQUIRED",
    } for error in reference_errors]
    if issues:
        return bound, issues, catalog

    resolved_entry = bound.values[0]
    if resolved_entry.target_id != target_id:
        return bound, [{
            "rule_code": "NUMERIC_REPAIR_TARGET_MISMATCH",
            "field_path": "values[0].target_id",
            "target_id": resolved_entry.target_id,
            "message": "参数关联到另一个机制作用点；本次局部修复没有被接受。",
            "parameter_label": entry.label,
            "resolution": "重新选择正确的作用点。",
            "requires_design_confirmation": True,
        }], catalog

    expanded = catalog.expand(bound, draft.standard_growth_curve)
    expanded_entry = expanded.values[0]
    if target.get("growth_policy") == "REQUIRED" and len(expanded_entry.level_values) != MAX_SKILL_LEVEL:
        return expanded, [{
            "rule_code": "NUMERIC_GROWTH_COVERAGE_REQUIRED",
            "field_path": f"values[0].level_values",
            "authoring_id": expanded_entry.authoring_id,
            "target_id": target_id,
            "message": f"{expanded_entry.label} 仍缺少完整等级 1–{MAX_SKILL_LEVEL} 成长。",
            "parameter_label": expanded_entry.label,
            "resolution": "补齐该目标的等级成长后重新验证。",
            "requires_design_confirmation": False,
        }], catalog

    return expanded, [], catalog


def _labelled_identity_options(labels: Mapping[str, str]) -> str:
    return "、".join(f"{identifier}（{label}）" for identifier, label in labels.items())


_COMBAT_GENERATION_QUALITY_CONTRACT = (
    "所有生成入口共用以下设计边界，包括首次创作、继续补全、重设计、局部修改、数值、命座与自动修复。"
    "Canon、人设资料和用户要求是创作依据；若 character_context 提供已确认的 weapon_design，必须将其作为普通攻击和技能动作表达的具体依据，"
    "不得只把武器名称放在背景说明里，也不得用职业刻板印象替代武器动作。用户未要求重做技能时，武器资料变化不能触发整套 SkillKit 自动改写。"
    "人物特点应改变具体的触发、行动、目标、资源循环、队伍交互或限制，"
    "不能只写成对角色可靠、勇敢或愿意承担责任的评价。"
    "玩家可见效果文本中，技能 description 和命座 effect 都是直接展示给玩家的规则说明，只写触发者/条件、作用对象、"
    "实际变化及必要的资源、状态、持续时间、次数或上限；不要混入人物分析、故事旁白、创作过程或策划理由。"
    "策划理由放在阶段 A 的 design_tradeoffs；mechanism_notes 只记录未被结构表达的机制关系或能力缺口，"
    "不得把任一内容拼接进 description 或 effect。技能名和演出性措辞可以体现人物气质，但不能改变规则含义。"
    "trigger、trigger_text、mode.condition 和 action.detail 应写真实战斗行为，不写人物评价或设计理由。"
    "状态或资源必须能追溯到定义、触发、变化及结束方式；引用已有项时使用其当前 ID 和名称，不得仅凭一个新术语假定其含义。"
    "允许提出新机制，但必须在本次提案中写清来源、触发、作用、消耗/结束方式，以及相关持续时间、次数和上限；"
    "Stage B 可用现有状态、资源和动作结构定义，无法结构化表达的部分留在 mechanism_notes 并保持未验证。"
    "当当前任务包含 C1–C6 时，必须引用当前技能组中真实存在的技能或机制，并写明触发、目标、强化内容及适用限制；"
    "命座新增机制须在该命座 effect 中完整解释，不得假设未定义状态已经存在。"
    "当当前任务包含数值时，只量化已明确的机制和 numeric_targets；不得从‘更顺畅’、‘更稳定’等含糊描述推断冷却、倍率、窗口、触发或新规则。"
    "生成技能或命座名称时，应同时尊重多个人物侧面与具体技能/命座变化，避免全组只重复一个特征、词根或句式；不设硬性禁字或模板。"
    "提交前检查因果关系与字段职责。结构有效但语义仍需打磨的内容必须保留并交给现有草稿审核/局部修复；"
    "不得因此丢弃有效提案、伪造验证结果或额外发起模型调用。"
    f"固定命座规则：C3 由程序组装：普通攻击、E、Q 等级 +{CONSTELLATION_3_SKILL_LEVEL_BONUS}；若配置 R，R 也 +{CONSTELLATION_3_SKILL_LEVEL_BONUS}；最高 15 级；被动与 Support 不受影响。"
    "AI 仅负责 C3 名称，不输出 C3 效果或其他机制；C1、C2、C4、C5、C6 仍由 AI 设计。项目没有固定 C5 技能等级提升规则。"
)


def _with_combat_generation_quality_contract(system_contract: str) -> str:
    """Apply one shared authoring boundary without duplicating it during repair."""

    if _COMBAT_GENERATION_QUALITY_CONTRACT in system_contract:
        return system_contract
    return f"{system_contract} {_COMBAT_GENERATION_QUALITY_CONTRACT}"


_CORE_STAGE_SYSTEM_CONTRACT = _with_combat_generation_quality_contract(
    "只输出 combat_skillkit_concept_ir_v2 JSON。仅创作定位、一个有因果关系和限制的核心机制、"
    "个人资源的主要收入/支出、核心循环与常规/进阶循环、晶裂队协同和设计取舍。"
    "core_mechanic.mechanic_features 必须列出机制实际依赖的机器语义：resource_tracking、state_lifecycle、support_axis、two_beat_axis、cooldown_charge、explicit_reaction、ordered_sampling、offbeat_timing、delayed_settlement、sequence_stack。"
    "可用自定义的小写 feature ID 补充清单外的新时序、资源、状态或协同语义；不要为了迁就现有解释器把新创意改成已有模板。"
    "只要涉及采样顺序、错拍窗口、延迟兑现或层数序列，就必须明确列出相应 feature；编译后若当前模拟器不支持，会标记 STRUCTURED_NOT_EXECUTABLE，不得简化成普通伤害。"
    "不得输出技能对象、技能效果、状态表、数值、命座、等级成长或 Canon 原文。"
    "身份只返回规范化 ID；字段中已确认的 Canon 身份必须保持原值，不得自行修改。"
    f"可选属性 ID：{_labelled_identity_options(COMBAT_SKILLKIT_ELEMENT_LABELS)}。"
    f"可选职业 ID：{_labelled_identity_options(COMBAT_SKILLKIT_PROFESSION_LABELS)}。"
    f"可选队伍职责 ID：{_labelled_identity_options(COMBAT_SKILLKIT_ROLE_LABELS)}。"
    "axis_support 是历史别名，统一映射为 support；协同轴职责放入技能机制描述，不作为新队伍职责 ID。"
    "晶裂协同只作为待审核提案，不宣称为正式规则。自然语言内容使用 brief 的语言。"
)
_SKILL_STAGE_SYSTEM_CONTRACT = _with_combat_generation_quality_contract(
    "只输出 combat_skillkit_skill_ir_v2 JSON。根据固定的阶段 A 核心机制展开普通攻击、被动、E、Q、Support 和 R 决策。"
    "trigger 和 trigger_text 是给人看的描述；只有 machine_event 才是机器事件。machine_event 只能选择 Schema 提供的事件 ID；"
    "若现有事件不能准确表达机制，machine_event 必须为 null，保留结构并让结果标为 STRUCTURED_NOT_EXECUTABLE，不能猜事件或退化成普通伤害。"
    "动作 Schema 按 kind 区分：伤害/治疗/护盾必需 unit；资源/状态动作必需 reference_id；其他类型不得输出这些字段。"
    "状态 Schema 按 lifecycle 区分：timed 不含 expires_on；event_bound 必须使用允许的机器事件 ID。"
    "SkillModeIRV2 的 mode.name 是稳定模式 ID；规则需要区分同一技能模式时，使用 skill_mode 条件的 expected_mode_id 精确引用该值。"
    "推演仅将已接受动作的所选模式 ID 传入机制事件，不要根据文本、未选模式或角色身份推断模式。"
    "Stage A 的创意范围不受模板限制。仅当核心机制不能由现有 actions/states 准确表达时，填写 mechanic_program；"
    "其中使用 generic_mechanic_proposal_v1 的有限事件、嵌套条件、状态、规则操作和调度原语。"
    "mechanic_program 的参数仅写 parameter_id、unit、purpose、growth_scaled；growth_scaled=false 时省略 skill_slot，true 时必须指定。"
    "条件只写所选 operator 允许的字段；skill_slot/skill_mode/skill_category 条件必须给出 actor_scope。"
    "event_parameter_compare 只比较数值；字符串相等/不等使用 event_parameter_match，并填写 parameter_key、comparison(eq/ne)、expected_value。"
    "紧凑示例：{\"operator\":\"skill_slot\",\"expected_skill_slot\":\"q\",\"actor_scope\":\"owner\"}；"
    "{\"operator\":\"event_parameter_match\",\"parameter_key\":\"phase\",\"comparison\":\"eq\",\"expected_value\":\"replay\"}。"
    "state_increment/state_decrement 已分别表示增加/减少，不得附加 direction。"
    "这两种操作只需 operation_id、operation、state_id、amount_parameter_id；direction 不属于它们的字段。"
    "Q 模式 actions 每项 1–4 个，整个 Stage B 最多 18 个动作和 6 个模式；DEFINED 的 Support 至少有一个结构化动作或模式。"
    "机制可表达部分放入 rules，无法表达部分保留 capability_gaps；不得把缺口伪装为普通伤害或声称已验证。"
    "feature_bindings 必须逐项把阶段 A 的 feature_id 映射到真实 rule_id 和非空 operation_ids。单个操作可服务多个 Feature，但所有共享绑定必须填写互不重复的 acceptance_expectation_ids；之后每个 ID 都必须由对应 feature_id 的不同预期行为和不同事件轨迹支持，操作存在本身不是验证证据。represented_feature_ids 仅作历史描述。未知原语只能记录为能力缺口，不可写入可执行规则。"
    "E/Q 必须显式声明 activation_cost_mode：COOLDOWN、CHARGES、RESOURCE 或 FREE；选择 FREE 即代表设计明确无冷却、无充能、无资源消耗。"
    "Q 的双拍伤害若需进入实验排轴结算，使用 machine_event axis_first_beat_bonus / axis_second_beat_bonus。"
    "不要输出身份、重复背景、数值、冷却、充能、倍率、命座或成长曲线。"
    "不得改变阶段 A 的机制、资源方向、循环、协同和取舍；不得添加 Canon 事实。"
    "文字使用 brief 的语言，动作说明简短且不要重复技能描述。"
)
_AUTHORING_STAGE_SYSTEM_CONTRACT = _with_combat_generation_quality_contract(
    "只输出 combat_skillkit_mechanic_intent_ir_v1 JSON。依据阶段 A 创作普攻、被动、E、Q、Support 和可选 R，"
    "skills 对象必须且只能使用 basic_attack（普攻）、passive（被动）、e、q、support、r 六个规范键；"
    "不得用 normal_attack 替代 basic_attack。R 不配置时也必须保留 r 键并填写 {\"status\":\"NO_SKILL\"}；配置 R 时填写完整技能对象并将 status 设为 DEFINED。"
    "每个必需技能须有名称、说明、触发条件及实际动作或模式；保留完整机制、资源消费和队伍交互。"
    "动作只表达 kind、timing_intent、带 namespace 标签的资源/状态引用、目标和效果；严禁输出 machine_event 或通用 reference_id。"
    "resource 引用必须使用 namespace=resource 的 resource 对象；state 与 condition_state 必须使用 namespace=state 的 state 对象。两种引用不可互换。"
    "每个 timing_intent 按 mechanic_contract.combinations 的 kind、技能槽、模式及状态操作约束选择；事件由编译器映射。"
    "资源获得/消费遵守 mechanic_contract.resource_bindings 的 Stage A 绑定，不得扩大槽位职责；R 可以完全不使用核心资源。"
    "普通 Skill Action 的 state_consumed 只表示同一技能实际执行 state_consume 后的结果；跨技能后续命中条件伤害必须另用 reactive_damage。"
    "状态条件伤害若由未来普攻/E/Q/R命中触发，必须使用 skill.reactive_damage，并写明 State 与 source_skill_slots；不能放进当前技能的 modes。"
    "reactive_damage 只映射到现有 Generic Runtime 的 direct_hit、state_exists、skill_slot/skill_mode 条件和可选 state_clear；不存在真实创建路径或状态会在 direct_hit 求值前过期时必须失败。"
    "persistent 状态没有自动过期，适用于保持至明确消费/清除；timed 状态持续时间由 Stage C 提供；event_bound direct_hit 会在 direct_hit 条件求值前被 Runtime 清除，不能用作等待下一次命中的状态。"
    "复杂机制使用已有 generic_mechanic_proposal_v1 的有限类型规则；action timing_intent 为空时必须附 runtime_gap，并在 mechanism_notes/capability_gaps 中标明缺口，不得伪装成普通伤害。"
    "当前已确认武器及人物设定以 character_creative_context 为准；旧技能攻击表现不是必须保留的约束。"
    "用 mechanism_notes 的短条目描述跨技能顺序、条件、创新机制及解释器未覆盖的细节。"
    "不要输出 machine_event、通用 reference_id、虚构执行证据或与 Runtime 无关的内部字段。"
    "不提供倍率、冷却具体值和命座，这些由阶段 C 设计。不得改变阶段 A 或添加 Canon 事实。"
)
_NUMERIC_STAGE_SYSTEM_CONTRACT = _with_combat_generation_quality_contract(
    "只输出 combat_skillkit_numeric_ir_v2 JSON。values 必须且只能填写 numeric_targets 中的 key 与非负数值。"
    "标准等级曲线由已给定的 curve_id 提供，默认用于所有伤害目标，不要输出标准曲线或重复成长锚点。"
    "只有某些伤害目标明确需要非标准成长时，才输出 growth_curve_overrides；每项包含唯一 curve_id、"
    "target_ids 和等级 6/12/15 的 factor 锚点，等级 1 固定为 1。每个目标至多归属一条自定义曲线。"
    "标准曲线不可用时，优先用一条 curve_id 小写的自定义曲线覆盖全部 CUSTOM_CURVE_REQUIRED 目标；"
    "CUSTOM_CURVE_REQUIRED 只是提示标记，绝不是 curve_id。"
    "C1–C6 必须完整。C3 只命名，不设计效果或机制；程序会按普通攻击、E、Q（配置 R 时也包含 R）+3、最高 15 级组装效果，被动和 Support 不受影响。"
    "其他命座不能承载技能等级提升。命座仅能使用以下结构化消费者："
    "C1 可增加 Q 模式第二拍间隔；C2 可声明目标失效时的一次性目标重排；C5 可修饰已声明 Q 模式的计时字段；"
    "C6 可声明在显式实验反应资格和第二拍完成后触发一次追击，并引用 Stage B 已定义的 Q 伤害目标及 0–2 的比例。"
    "generic_mechanic_program 的 numeric_targets 可由稳定 mechanic_<parameter_id> 目标引用；"
    "generic mechanic_modifiers 只允许用稳定 rule_id、condition_id、parameter_id 进行受控修饰，不能按数组下标定位。"
    "未填写结构化修饰的命座保留为 PROPOSAL_ONLY 文本提案，不得声称已模拟。"
    "禁止输出逐级倍率表、技能或机制对象。"
    "不得新增目标路径、改变阶段 A/B、改写技能机制或身份。"
    "编译器确定性展开所有等级倍率并写入 C3 的结构修饰。数值与非标准曲线均为待审核提案，不是 Canon。"
)


class _SkillNameHardNegativeError(ValueError):
    """Safe hard errors plus private examples used only for bounded regeneration."""

    def __init__(self, issues: list[dict[str, str]], examples: list[str]) -> None:
        super().__init__(_SKILL_NAME_HARD_RULE)
        self.issues = copy.deepcopy(issues)
        self.examples = list(examples)


class _StagedGenerationFailure(Exception):
    """Bounded safe failure for one persisted generation stage."""

    def __init__(
        self,
        *,
        code: str,
        message: str,
        stage: str,
        reason_code: str,
        details: Mapping[str, Any],
        audit: Mapping[str, Any] | None = None,
        repair_candidate: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(code)
        self.code = code
        self.message = message
        self.stage = stage
        self.reason_code = reason_code
        self.details = dict(details)
        self.audit = dict(audit) if audit is not None else None
        # Raw proposals stay in the encrypted artifact store. This optional
        # in-memory projection is only used to construct one targeted repair.
        self.repair_candidate = (
            copy.deepcopy(dict(repair_candidate))
            if isinstance(repair_candidate, Mapping)
            else None
        )


class _AutoRepairAlreadyReserved(Exception):
    """A second worker observed the persisted one-shot repair reservation."""


class CombatSkillKitDesignerApplication:
    """Compose the local Canon adapter, strict kit contract, SQLite drafts and AI route."""

    def __init__(
        self,
        database_path: str | Path,
        *,
        world_adapter: LocalCombatWorldAdapter | None = None,
        live_provider_resolver: Callable[[], Any] | None = None,
        model_factory: Callable[[Any], Any] | None = None,
        response_artifact_store: StageResponseArtifactStore | None = None,
        generation_mode: str | None = None,
    ) -> None:
        self.database_path = Path(database_path)
        self.world = world_adapter or LocalCombatWorldAdapter()
        self.live_provider_resolver = live_provider_resolver
        # INVARIANT: generation_mode 是服务层自己的判定依据，不能只依赖
        # live_provider_resolver 是否为 None。Web 装配层会无条件注入
        # provider_settings.resolve_for_live（永不为 None），因此「resolver
        # 非空」无法区分 offline 与 live。
        # COMPAT: 默认 None 表示「未显式声明模式」，此时维持改造前的行为
        # （有 resolver 即视为可用），以兼容既有直接构造服务的测试与调用方。
        # Web 装配层总会显式传入 generation_mode，因此生产路径不会被放宽。
        self.generation_mode = generation_mode
        self.model_factory = model_factory
        self.response_artifact_store = response_artifact_store
        self._generation_executor = ThreadPoolExecutor(
            max_workers=_ACTIVE_GENERATION_WORKERS,
            thread_name_prefix="combat-skillkit-generation",
        )
        self._generation_capacity = BoundedSemaphore(_ACTIVE_GENERATION_WORKERS)

    def shutdown(self) -> None:
        """Stop accepting new runs without hiding in-flight provider uncertainty."""

        self._generation_executor.shutdown(wait=False, cancel_futures=False)

    def recover_after_restart(self) -> int:
        """Mark tasks owned by the previous local service process as uncertain."""

        with PersistenceUnitOfWork(self.database_path) as unit:
            return unit.combat_skillkit_generation_runs.mark_active_interrupted()

    def start_ai_generation(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Persist and queue a bounded four-phase Creative IR generation run."""

        prepared = self._prepare_staged_generation(payload)
        provider = self._provider_configuration()
        if not self._generation_capacity.acquire(blocking=False):
            raise WebApplicationError(
                "COMBAT_SKILLKIT_GENERATION_CAPACITY_REACHED",
                "当前已有两项技能组生成任务正在执行；请等待任务结束后再提交。",
                status_code=429,
                stage="generation_queue",
                retryable=False,
            )

        run_id = uuid4().hex
        try:
            with PersistenceUnitOfWork(self.database_path) as unit:
                record = unit.combat_skillkit_generation_runs.create(
                    run_id,
                    character_id=prepared["character_id"],
                    source_fingerprint=prepared["source_fingerprint"],
                    brief=prepared["brief"],
                    character_context=prepared["character_context"],
                    provider=provider.route.provider_id,
                    model=provider.route.model_id,
                    scope=(
                        ["all", _PRODUCT_WORKBENCH_SCOPE]
                        if prepared["workflow_mode"] == "product_workbench_vnext"
                        else ["all"]
                    ),
                    base_kit=prepared["current_kit"],
                    # Pipeline v4 records the user's click-time consent to one
                    # bounded AI correction per stage. Legacy runs stay v3.
                    pipeline_version=_STAGED_PIPELINE_VERSION,
                )
        except sqlite3.IntegrityError as error:
            self._generation_capacity.release()
            if "one_active_combat_skillkit_run_per_character" in str(error) or "UNIQUE constraint failed" in str(error):
                raise _conflict_error("该角色已有一项生成任务正在执行，请先等待或取消现有任务。") from None
            raise WebApplicationError(
                "COMBAT_SKILLKIT_RUN_PERSISTENCE_FAILED",
                "生成任务未能安全保存，因此没有发起模型请求。",
                status_code=500,
                stage="generation_persistence",
                retryable=False,
                details={"reason_code": "RUN_CREATE_FAILED"},
            ) from None
        except Exception:
            self._generation_capacity.release()
            raise

        try:
            self._submit_generation_worker(run_id, provider, start_stage="core_concept")
        except RuntimeError:
            self._generation_capacity.release()
            self._mark_run_failed_before_provider(
                run_id,
                stage="core_concept",
                code="COMBAT_SKILLKIT_WORKER_UNAVAILABLE",
                reason_code="GENERATION_WORKER_UNAVAILABLE",
            )
            with PersistenceUnitOfWork(self.database_path) as unit:
                record = unit.combat_skillkit_generation_runs.get(run_id)
        return self._generation_run_payload(record)

    def get_ai_generation_run(self, run_id: str) -> dict[str, Any]:
        self._recover_authoring_name_attempts(run_id)
        with PersistenceUnitOfWork(self.database_path) as unit:
            record = _get_generation_run(unit, run_id)
        return self._generation_run_payload(record)

    def latest_ai_generation_run(self, character_id: str) -> dict[str, Any] | None:
        with PersistenceUnitOfWork(self.database_path) as unit:
            record = unit.combat_skillkit_generation_runs.latest_for_character(character_id)
        if record is not None:
            self._recover_authoring_name_attempts(record.run_id)
            with PersistenceUnitOfWork(self.database_path) as unit:
                record = unit.combat_skillkit_generation_runs.latest_for_character(character_id)
        return self._generation_run_payload(record) if record is not None else None

    def _recover_authoring_name_attempts(self, run_id: str) -> None:
        """Complete a reserved name audit from its encrypted response without a new call."""

        if self.response_artifact_store is None:
            return
        with PersistenceUnitOfWork(self.database_path) as unit:
            run = _get_generation_run(unit, run_id)
            reservations = [
                copy.deepcopy(dict(item)) for item in run.audits
                if isinstance(item, Mapping)
                and item.get("stage") == "authoring_name"
                and item.get("attempt_state") == "STARTING"
                and isinstance(item.get("attempt_id"), str)
                and isinstance(item.get("response_artifact_id"), str)
            ]
            draft_record = next((record for record in unit.combat_skillkit_drafts.list()
                                 if record.schema_version == "combat_authoring_draft_v1"
                                 and record.payload.get("run_id") == run_id), None)
        if not reservations or draft_record is None:
            return

        authoring = CombatAuthoringDraftV1.model_validate(draft_record.payload)
        for reservation in reservations:
            attempt_id = reservation["attempt_id"]
            try:
                artifact = self.response_artifact_store.load(reservation["response_artifact_id"], expected_run_id=run_id)
            except StageResponseArtifactError:
                continue
            structured_output = artifact.get("structured_output")
            if not isinstance(structured_output, Mapping):
                continue
            target_type = reservation.get("target_type")
            target_id = reservation.get("target_id")
            target_ids = reservation.get("target_ids")
            expected_targets = [
                {"target_id": item_id} for item_id in target_ids
                if isinstance(item_id, str)
            ] if isinstance(target_ids, list) else []
            try:
                recovered_hard_errors: list[dict[str, str]] = []
                proposal, validation_warnings = _sanitize_authoring_name_proposal(
                    structured_output,
                    target_type=target_type,
                    target_id=target_id,
                    expected_targets=expected_targets,
                    draft=authoring,
                    check_existing_collisions=False,
                    enforce_skill_name_policy=True,
                    hard_errors=recovered_hard_errors,
                    enforce_constellation_name_policy=reservation.get("name_policy_version") == _CONSTELLATION_NAME_POLICY_VERSION,
                    naming_intent=NamingIntent(reservation.get("naming_intent") or "NEW"),
                    original_names=reservation.get("original_names"),
                    rejected_names=reservation.get("rejected_names"),
                )
            except Exception as error:
                self._finish_authoring_skill_attempt(run_id, attempt_id, {
                    "outcome": "FAILED",
                    "provider_call_status": "RESPONSE_RECEIVED",
                    "exception_type": type(error).__name__,
                    "response_contract": COMBAT_AUTHORING_NAME_IR_V1,
                    "response_artifact_status": "AVAILABLE",
                })
                continue

            self._finish_authoring_skill_attempt(run_id, attempt_id, {
                "stage": "authoring_name",
                "outcome": "SUCCEEDED",
                "provider_call_status": "RESPONSE_RECEIVED",
                "provider": artifact.get("provider"),
                "model": artifact.get("model"),
                "provider_request_id": artifact.get("request_id"),
                "usage": artifact.get("usage"),
                "finish_reason": artifact.get("finish_reason"),
                "attempt_count": 1,
                "response_contract": COMBAT_AUTHORING_NAME_IR_V1,
                "response_artifact_status": "AVAILABLE",
                "response_artifact_id": reservation["response_artifact_id"],
                "proposal_payload": proposal.model_dump(mode="json"),
                "target_ids": [item.target_id for item in proposal.items],
                "validation_warnings": validation_warnings,
                "latest_applied_revision": reservation.get("expected_revision"),
                "applied_names": {},
                "hard_errors": [*reservation.get("hard_errors", []), *recovered_hard_errors],
                "provider_calls_started": 2 if reservation.get("name_regeneration_reserved") else 1,
                "regeneration_status": "SUCCEEDED" if reservation.get("name_regeneration_reserved") else "NOT_NEEDED",
            })

    def cancel_ai_generation_run(self, run_id: str) -> dict[str, Any]:
        with PersistenceUnitOfWork(self.database_path) as unit:
            try:
                record = unit.combat_skillkit_generation_runs.request_cancel(run_id)
            except PersistenceRecordNotFoundError:
                raise WebApplicationError(
                    "COMBAT_SKILLKIT_RUN_NOT_FOUND",
                    "没有找到这项技能组生成任务。",
                    status_code=404,
                    stage="generation_run",
                    retryable=False,
                ) from None
        return self._generation_run_payload(record)

    def resume_ai_generation_run(self, run_id: str) -> dict[str, Any]:
        """Explicitly retry only the failed stage; never replay a paid earlier stage."""

        if not self._generation_capacity.acquire(blocking=False):
            raise WebApplicationError(
                "COMBAT_SKILLKIT_GENERATION_CAPACITY_REACHED",
                "当前已有两项技能组生成任务正在执行；请等待任务结束后再恢复。",
                status_code=429,
                stage="generation_queue",
                retryable=False,
            )
        try:
            with PersistenceUnitOfWork(self.database_path) as unit:
                repo = unit.combat_skillkit_generation_runs
                record = _get_generation_run(unit, run_id)
                if record.status not in {"FAILED", "INTERRUPTED_UNKNOWN", "CANCELLED"}:
                    raise _conflict_error("只有失败、已取消或中断的任务可以恢复。")
                if record.resume_count >= 1:
                    raise _conflict_error("此任务已使用一次人工恢复额度；请检查结果后另行发起新任务。")
                if record.pipeline_version not in {3, _STAGED_PIPELINE_VERSION}:
                    raise WebApplicationError(
                        "COMBAT_SKILLKIT_PIPELINE_VERSION_UNSUPPORTED",
                        "这是旧版生成任务；原阶段结果仍可查看，但不能用新版契约恢复。",
                        status_code=409,
                        stage="generation_resume",
                        retryable=False,
                    )
                start_stage = _resume_stage(record)
                if record.pipeline_version >= _AUTO_REPAIR_PIPELINE_VERSION:
                    stage_attempts = _provider_attempt_count(record.audits, stage=start_stage)
                    total_attempts = _provider_attempt_count(record.audits)
                    if start_stage in _STAGED_PROVIDER_PHASES and (
                        stage_attempts >= _manual_resume_stage_limit(record, start_stage)
                        or total_attempts >= _MAX_PROVIDER_CALLS_PER_RUN
                    ):
                        raise _conflict_error(
                            "此任务已达到阶段或整次生成的模型调用上限；请检查已保留结果后再决定是否另开新任务。"
                        )
                base_kit = record.base_kit
                if start_stage in {"numeric_constellations", "compile"}:
                    base_kit = self._refresh_growth_curve_snapshot(record)
                stage_status = dict(record.stage_status)
                if start_stage == "compile":
                    stage_status["mechanism_validation"] = "NOT_STARTED"
                    stage_status["human_review"] = "NOT_STARTED"
                stage_status[start_stage] = "QUEUED"
                queued = repo.update(
                    run_id,
                    expected_revision=record.revision,
                    status="QUEUED",
                    current_stage=start_stage,
                    base_kit=base_kit,
                    stage_status=stage_status,
                    error=None,
                    cancel_requested=False,
                    resume_count=record.resume_count + 1,
                )
        except sqlite3.IntegrityError:
            self._generation_capacity.release()
            raise _conflict_error("该角色已有一项生成任务正在执行，不能同时恢复。") from None
        except Exception:
            self._generation_capacity.release()
            raise

        try:
            provider = None
            if start_stage != "compile":
                provider = self._provider_configuration()
                if (
                    provider.route.provider_id != queued.provider
                    or provider.route.model_id != queued.model
                ):
                    raise WebApplicationError(
                        "COMBAT_SKILLKIT_RESUME_PROVIDER_CHANGED",
                        "当前 Provider 或模型与原任务不同；为避免混合两种模型的设计结果，未恢复任务。",
                        status_code=409,
                        stage="generation_configuration",
                        retryable=False,
                        details={"provider": queued.provider, "model": queued.model},
                    )
            self._submit_generation_worker(run_id, provider, start_stage=start_stage)
        except WebApplicationError:
            self._generation_capacity.release()
            self._restore_resume_failure(queued)
            raise
        except RuntimeError:
            self._generation_capacity.release()
            self._restore_resume_failure(queued)
            raise WebApplicationError(
                "COMBAT_SKILLKIT_WORKER_UNAVAILABLE",
                "生成工作线程不可用；任务仍保留在失败状态。",
                status_code=503,
                stage="generation_queue",
                retryable=False,
            ) from None
        except Exception:
            self._generation_capacity.release()
            self._restore_resume_failure(queued)
            raise
        with PersistenceUnitOfWork(self.database_path) as unit:
            record = unit.combat_skillkit_generation_runs.get(run_id)
        return self._generation_run_payload(record)

    def delete_numeric_response_artifact(self, run_id: str) -> dict[str, Any]:
        if self.response_artifact_store is None:
            raise WebApplicationError(
                "COMBAT_SKILLKIT_DIAGNOSTIC_STORAGE_UNAVAILABLE",
                "本机没有可用的私有诊断存储。",
                status_code=503,
                stage="generation_diagnostics",
                retryable=False,
            )
        with PersistenceUnitOfWork(self.database_path) as unit:
            record = _get_generation_run(unit, run_id)
            error = copy.deepcopy(record.error)
            details = error.get("details") if isinstance(error, dict) else None
            artifact_id = details.get("diagnostic_artifact_id") if isinstance(details, Mapping) else None
            if not isinstance(artifact_id, str):
                raise WebApplicationError(
                    "COMBAT_SKILLKIT_DIAGNOSTIC_ARTIFACT_UNAVAILABLE",
                    "此任务没有可删除的诊断副本。",
                    status_code=404,
                    stage="generation_diagnostics",
                    retryable=False,
                )
            self.response_artifact_store.delete(artifact_id)
            updated_details = dict(details)
            updated_details.pop("diagnostic_artifact_id", None)
            updated_details.pop("diagnostic_artifact_expires_at", None)
            updated_details["diagnostic_artifact_status"] = "DELETED"
            error["details"] = updated_details
            record = unit.combat_skillkit_generation_runs.update(
                run_id,
                expected_revision=record.revision,
                error=error,
            )
        return self._generation_run_payload(record)

    def replay_stage_response(self, run_id: str, stage: str) -> dict[str, Any]:
        """Revalidate one encrypted response offline without advancing to an LLM stage."""

        if stage == "numeric_constellations":
            return self.replay_numeric_stage_response(run_id)
        if stage not in {"core_concept", "skill_mechanics"}:
            raise _request_error("只能重放已保存的 Stage A、B 或 C 响应。")
        if self.response_artifact_store is None:
            raise WebApplicationError(
                "COMBAT_SKILLKIT_DIAGNOSTIC_STORAGE_UNAVAILABLE",
                "本机没有可用的私有诊断存储，无法离线重放。",
                status_code=503,
                stage="generation_diagnostics",
                retryable=False,
            )
        with PersistenceUnitOfWork(self.database_path) as unit:
            record = _get_generation_run(unit, run_id)
        if record.status != "FAILED" or record.current_stage != stage:
            raise _conflict_error("只有当前失败阶段可以进行离线重放。")
        error = record.error if isinstance(record.error, Mapping) else {}
        details = error.get("details") if isinstance(error, Mapping) else None
        artifact_id = details.get("diagnostic_artifact_id") if isinstance(details, Mapping) else None
        if not isinstance(artifact_id, str):
            raise WebApplicationError(
                "COMBAT_SKILLKIT_DIAGNOSTIC_ARTIFACT_UNAVAILABLE",
                "此历史阶段没有保存加密响应，无法离线重放。",
                status_code=409,
                stage="generation_diagnostics",
                retryable=False,
                details={"diagnostic_artifact_status": "NOT_SAVED"},
            )

        normalization_operations: list[dict[str, str]] = []
        response_for_validation: Mapping[str, Any] | None = None
        expected_contract = COMBAT_SKILLKIT_CONCEPT_IR_V2 if stage == "core_concept" else None
        try:
            artifact = self.response_artifact_store.load(
                artifact_id,
                expected_run_id=run_id,
            )
            accepted_contracts = (
                {expected_contract}
                if expected_contract is not None
                else {COMBAT_SKILLKIT_AUTHORING_IR_V1, COMBAT_SKILLKIT_SKILL_IR_V2}
            )
            if artifact["stage"] != stage or artifact["response_contract"] not in accepted_contracts:
                raise StageResponseArtifactError("ARTIFACT_STAGE_CONTRACT_MISMATCH")
            expected_contract = artifact["response_contract"]
            if artifact["truncated"]:
                self._record_artifact_replay_failure(
                    run_id, "TRUNCATED_RESPONSE_CANNOT_BE_REPLAYED"
                )
                with PersistenceUnitOfWork(self.database_path) as unit:
                    current = _get_generation_run(unit, run_id)
                return self._generation_run_payload(current)
            response = artifact.get("structured_output")
            if response is None:
                try:
                    response = json.loads(artifact.get("raw_response", ""))
                except json.JSONDecodeError:
                    self._record_artifact_replay_failure(
                        run_id, "SAVED_RESPONSE_JSON_INVALID"
                    )
                    with PersistenceUnitOfWork(self.database_path) as unit:
                        current = _get_generation_run(unit, run_id)
                    return self._generation_run_payload(current)
            if not isinstance(response, Mapping):
                raise StageResponseArtifactError("ARTIFACT_RESPONSE_ROOT_INVALID")
            response_for_validation = response
            if stage == "core_concept":
                proposal = CombatSkillKitConceptIRV2.model_validate(response)
                next_stage = "skill_mechanics"
            else:
                if record.core_proposal is None:
                    raise _resume_state_error("已保存的核心玩法阶段不存在。")
                if response.get("schema_version") != expected_contract:
                    raise StageResponseArtifactError("ARTIFACT_RESPONSE_CONTRACT_MISMATCH")
                concept = concept_ir_from_payload(record.core_proposal)
                response_for_validation, normalization_operations = normalize_stage_b_response_v2(response, concept)
                validate_stage_b_skill_slots(response_for_validation)
                if expected_contract == COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1:
                    authoring = CombatSkillKitMechanicIntentIRV1.model_validate(response_for_validation)
                    proposal = compile_skillkit_mechanic_intent(authoring, concept)
                elif expected_contract == COMBAT_SKILLKIT_AUTHORING_IR_V1:
                    authoring = CombatSkillKitAuthoringIRV1.model_validate(response_for_validation)
                    proposal = authoring_to_mechanics(authoring)
                else:
                    proposal = CombatSkillKitMechanicIRV2.model_validate(response_for_validation)
                validate_mechanics_against_concept(concept, proposal)
                next_stage = "numeric_constellations"
        except StageResponseArtifactError as artifact_error:
            self._record_artifact_replay_failure(run_id, artifact_error.reason_code)
            with PersistenceUnitOfWork(self.database_path) as unit:
                current = _get_generation_run(unit, run_id)
            return self._generation_run_payload(current)
        except ValidationError as validation_error:
            current_field_errors = _safe_validation_field_errors(
                validation_error,
                response_for_validation,
            )
            current_field_paths = _safe_validation_error_paths(validation_error)
            prior_paths = _safe_stored_field_paths(details)
            self._record_artifact_replay_failure(
                run_id,
                "STAGE_RESPONSE_SCHEMA_INVALID",
                field_errors=current_field_errors,
                field_paths=current_field_paths,
                normalization_operations=normalization_operations,
                resolved_field_paths=sorted(set(prior_paths) - set(current_field_paths)),
            )
            with PersistenceUnitOfWork(self.database_path) as unit:
                current = _get_generation_run(unit, run_id)
            return self._generation_run_payload(current)
        except CreativeIRValidationError as validation_error:
            current_field_paths = list(validation_error.field_paths)
            prior_paths = _safe_stored_field_paths(details)
            self._record_artifact_replay_failure(
                run_id,
                validation_error.reason_code,
                field_errors=_safe_creative_ir_field_errors(
                    validation_error,
                    response if "response" in locals() else None,
                ),
                field_paths=current_field_paths,
                normalization_operations=normalization_operations,
                resolved_field_paths=sorted(set(prior_paths) - set(current_field_paths)),
            )
            with PersistenceUnitOfWork(self.database_path) as unit:
                current = _get_generation_run(unit, run_id)
            return self._generation_run_payload(current)

        proposal_payload = proposal.model_dump(mode="json")
        with PersistenceUnitOfWork(self.database_path) as unit:
            current = _get_generation_run(unit, run_id)
            if current.revision != record.revision or current.status != "FAILED" or current.current_stage != stage:
                raise _conflict_error("任务在离线重放期间发生变化，请重新读取任务状态。")
            stage_status = dict(current.stage_status)
            stage_status[stage] = "SUCCEEDED"
            stage_status[next_stage] = "FAILED"
            artifact_details = {
                key: details[key]
                for key in (
                    "diagnostic_artifact_id",
                    "diagnostic_artifact_expires_at",
                    "diagnostic_artifact_status",
                    "diagnostic_artifact_stage",
                    "diagnostic_artifact_truncated",
                )
                if isinstance(details, Mapping) and key in details
            }
            audits = [*current.audits, {
                "stage": stage,
                "outcome": "OFFLINE_REPLAY_SUCCEEDED",
                "provider": current.provider,
                "model": current.model,
                "response_contract": expected_contract,
                "provider_call_status": "NOT_CALLED",
                "finish_reason": artifact.get("finish_reason"),
                "usage": artifact.get("usage"),
                "normalization_operations": normalization_operations,
            }]
            changes: dict[str, Any] = {
                "status": "FAILED",
                "current_stage": next_stage,
                "stage_status": stage_status,
                "audits": audits,
                "error": {
                    "code": "COMBAT_SKILLKIT_OFFLINE_REPLAY_SUCCEEDED",
                    "stage": next_stage,
                    "reason_code": "OFFLINE_REPLAY_STAGE_ACCEPTED",
                    "message": "已保存响应通过离线校验；下一阶段未自动执行，也没有调用模型。",
                    "details": {
                        "offline_replay_status": "SUCCEEDED",
                        "offline_replay_provider_call_status": "NOT_CALLED",
                        "next_stage": next_stage,
                        "normalization_operations": normalization_operations,
                        **artifact_details,
                    },
                },
            }
            changes["core_proposal" if stage == "core_concept" else "skill_proposal"] = proposal_payload
            if stage == "skill_mechanics":
                self._merge_missing_authoring_skills_in_unit(
                    unit,
                    current,
                    proposal_payload,
                )
            result = unit.combat_skillkit_generation_runs.update(
                run_id,
                expected_revision=current.revision,
                **changes,
            )
        return self._generation_run_payload(result)

    def replay_numeric_stage_response(self, run_id: str) -> dict[str, Any]:
        """Replay a protected Stage C response and continue with compile only."""

        if self.response_artifact_store is None:
            raise WebApplicationError(
                "COMBAT_SKILLKIT_DIAGNOSTIC_STORAGE_UNAVAILABLE",
                "本机没有可用的私有诊断存储，无法离线重放。",
                status_code=503,
                stage="generation_diagnostics",
                retryable=False,
            )
        if not self._generation_capacity.acquire(blocking=False):
            raise WebApplicationError(
                "COMBAT_SKILLKIT_GENERATION_CAPACITY_REACHED",
                "当前已有两项技能组生成任务正在执行；请等待任务结束后再重放。",
                status_code=429,
                stage="generation_queue",
                retryable=False,
            )
        try:
            with PersistenceUnitOfWork(self.database_path) as unit:
                record = _get_generation_run(unit, run_id)
            if record.status != "FAILED" or record.current_stage != "numeric_constellations":
                raise _conflict_error("只有失败于数值与命座阶段的任务可以离线重放。")
            error = record.error if isinstance(record.error, Mapping) else {}
            details = error.get("details") if isinstance(error, Mapping) else None
            artifact_id = details.get("diagnostic_artifact_id") if isinstance(details, Mapping) else None
            if not isinstance(artifact_id, str):
                raise WebApplicationError(
                    "COMBAT_SKILLKIT_DIAGNOSTIC_ARTIFACT_UNAVAILABLE",
                    "此历史任务未保存 Stage C 结构化响应，无法离线重放。",
                    status_code=409,
                    stage="generation_diagnostics",
                    retryable=False,
                    details={"diagnostic_artifact_status": "NOT_SAVED"},
                )
            artifact = self.response_artifact_store.load(
                artifact_id,
                expected_run_id=run_id,
            )
            if artifact["stage"] != "numeric_constellations":
                raise StageResponseArtifactError("ARTIFACT_STAGE_MISMATCH")
            if artifact["truncated"]:
                self._record_artifact_replay_failure(
                    run_id, "TRUNCATED_RESPONSE_CANNOT_BE_REPLAYED"
                )
                with PersistenceUnitOfWork(self.database_path) as unit:
                    record = _get_generation_run(unit, run_id)
                return self._generation_run_payload(record)
            response = artifact.get("structured_output")
            if response is None:
                try:
                    response = json.loads(artifact.get("raw_response", ""))
                except json.JSONDecodeError:
                    self._record_artifact_replay_failure(
                        run_id, "SAVED_RESPONSE_JSON_INVALID"
                    )
                    with PersistenceUnitOfWork(self.database_path) as unit:
                        record = _get_generation_run(unit, run_id)
                    return self._generation_run_payload(record)
            if artifact["response_contract"] != COMBAT_SKILLKIT_NUMERIC_IR_V2:
                raise StageResponseArtifactError("LEGACY_CONTRACT_READ_ONLY")
            concept = concept_ir_from_payload(record.core_proposal)
            mechanics = mechanics_ir_from_payload(record.skill_proposal, concept=concept)
            targets = build_numeric_targets(concept, mechanics)
            numeric, operations = normalize_numeric_ir_response(response, targets)
            standard_curve = record.base_kit.get("_numeric_growth_curve_snapshot")
            validate_numeric_ir_v2(
                numeric,
                targets,
                standard_growth_curve=(standard_curve if isinstance(standard_curve, dict) else None),
            )
        except StageResponseArtifactError as error:
            self._generation_capacity.release()
            self._record_artifact_replay_failure(run_id, error.reason_code)
            with PersistenceUnitOfWork(self.database_path) as unit:
                record = _get_generation_run(unit, run_id)
            return self._generation_run_payload(record)
        except ValidationError as error:
            self._generation_capacity.release()
            self._record_artifact_replay_failure(
                run_id,
                "STAGE_RESPONSE_SCHEMA_INVALID",
                field_errors=_safe_validation_field_errors(error, response if "response" in locals() else None),
            )
            with PersistenceUnitOfWork(self.database_path) as unit:
                record = _get_generation_run(unit, run_id)
            return self._generation_run_payload(record)
        except CreativeIRValidationError as error:
            self._generation_capacity.release()
            self._record_artifact_replay_failure(
                run_id,
                error.reason_code,
                field_errors=_safe_creative_ir_field_errors(error, response if "response" in locals() else None),
                field_paths=list(error.field_paths),
            )
            with PersistenceUnitOfWork(self.database_path) as unit:
                record = _get_generation_run(unit, run_id)
            return self._generation_run_payload(record)
        except Exception:
            self._generation_capacity.release()
            raise

        try:
            with PersistenceUnitOfWork(self.database_path) as unit:
                current = _get_generation_run(unit, run_id)
                if (
                    current.revision != record.revision
                    or current.status != "FAILED"
                    or current.current_stage != "numeric_constellations"
                ):
                    raise _conflict_error("任务在离线重放期间发生变化，请重新读取任务状态。")
                stage_status = dict(current.stage_status)
                stage_status["numeric_constellations"] = "SUCCEEDED"
                stage_status["compile"] = "QUEUED"
                stage_status["mechanism_validation"] = "NOT_STARTED"
                stage_status["human_review"] = "NOT_STARTED"
                unit.combat_skillkit_generation_runs.update(
                    run_id,
                    expected_revision=current.revision,
                    status="QUEUED",
                    current_stage="compile",
                    stage_status=stage_status,
                    numeric_proposal=numeric.model_dump(mode="json"),
                    error=None,
                    cancel_requested=False,
                )
            try:
                self._submit_generation_worker(run_id, None, start_stage="compile")
            except RuntimeError:
                self._generation_capacity.release()
                self._mark_run_failed_before_provider(
                    run_id,
                    stage="compile",
                    code="COMBAT_SKILLKIT_WORKER_UNAVAILABLE",
                    reason_code="GENERATION_WORKER_UNAVAILABLE",
                )
            with PersistenceUnitOfWork(self.database_path) as unit:
                result = unit.combat_skillkit_generation_runs.get(run_id)
            payload = self._generation_run_payload(result)
            if operations:
                payload["offline_replay_operations"] = operations
            return payload
        except Exception:
            self._generation_capacity.release()
            raise

    def get_stage_b_repair_workspace(self, run_id: str) -> dict[str, Any]:
        """Return an editable normalized copy while keeping the encrypted source immutable."""

        (
            record,
            details,
            source_artifact,
            base_proposal,
            concept,
            normalization_operations,
            repair_metadata,
        ) = self._load_stage_b_repair_context(run_id)
        working_artifact_id = repair_metadata.get("working_artifact_id")
        if isinstance(working_artifact_id, str):
            try:
                working_artifact = self.response_artifact_store.load(
                    working_artifact_id,
                    expected_run_id=run_id,
                )
            except StageResponseArtifactError as error:
                raise WebApplicationError(
                    "COMBAT_SKILLKIT_REPAIR_REVISION_UNAVAILABLE",
                    "已保存的加密修复修订不可读取；原始响应仍保留。",
                    status_code=409,
                    stage="generation_repair",
                    retryable=False,
                    details={"reason_code": error.reason_code},
                ) from None
            if (
                working_artifact.get("stage") != "skill_mechanics"
                or working_artifact.get("response_contract") != COMBAT_SKILLKIT_SKILL_IR_V2
                or working_artifact.get("truncated") is not False
            ):
                raise StageResponseArtifactError("REPAIR_ARTIFACT_METADATA_INVALID")
            working_proposal = working_artifact.get("structured_output")
            if not isinstance(working_proposal, Mapping):
                raise StageResponseArtifactError("REPAIR_ARTIFACT_RESPONSE_INVALID")
            working_proposal = copy.deepcopy(dict(working_proposal))
        else:
            working_proposal = copy.deepcopy(base_proposal)

        validation = self._validate_stage_b_repair_proposal(
            concept,
            working_proposal,
        )
        repair_revision = repair_metadata.get("revision", 0)
        if isinstance(repair_revision, bool) or not isinstance(repair_revision, int):
            raise StageResponseArtifactError("REPAIR_REVISION_INVALID")
        source_digest = _stage_b_source_digest(source_artifact)
        base_digest = _content_sha256(base_proposal)
        stored_source_digest = repair_metadata.get("source_digest")
        stored_base_digest = repair_metadata.get("base_digest")
        if stored_source_digest not in (None, source_digest) or stored_base_digest not in (None, base_digest):
            raise _conflict_error("失败响应来源已变化；请重新加载修复工作区。")
        return {
            "schema_version": "combat-skillkit-stage-b-repair/1",
            "run_id": run_id,
            "stage": "skill_mechanics",
            "status": repair_metadata.get("status", "NOT_SAVED"),
            "run_revision": record.revision,
            "repair_revision": repair_revision,
            "source_artifact_id": details.get("diagnostic_artifact_id"),
            "source_digest": source_digest,
            "base_digest": base_digest,
            "working_artifact_id": working_artifact_id,
            "working_digest": _content_sha256(working_proposal),
            "base_proposal": base_proposal,
            "working_proposal": working_proposal,
            "normalization_operations": normalization_operations,
            "diff": _json_diff(base_proposal, working_proposal),
            "change_history": copy.deepcopy(repair_metadata.get("history", [])),
            "validation": validation,
            "mechanism_execution_status": "NOT_RUN",
        }

    def save_stage_b_repair_workspace(
        self,
        run_id: str,
        payload: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Persist only editable Stage B fields in a new encrypted artifact revision."""

        (
            record,
            details,
            source_artifact,
            base_proposal,
            _concept,
            _normalization_operations,
            repair_metadata,
        ) = self._load_stage_b_repair_context(run_id)
        expected_run_revision = payload.get("expected_run_revision")
        expected_repair_revision = payload.get("expected_repair_revision")
        if (
            isinstance(expected_run_revision, bool)
            or not isinstance(expected_run_revision, int)
            or isinstance(expected_repair_revision, bool)
            or not isinstance(expected_repair_revision, int)
        ):
            raise _request_error("修复保存请求缺少有效的版本号。")
        if expected_run_revision != record.revision:
            raise _conflict_error("任务状态已变化；请重新读取修复工作区。")
        current_repair_revision = repair_metadata.get("revision", 0)
        if (
            isinstance(current_repair_revision, bool)
            or not isinstance(current_repair_revision, int)
            or isinstance(expected_repair_revision, bool)
            or not isinstance(expected_repair_revision, int)
            or expected_repair_revision != current_repair_revision
        ):
            raise _conflict_error("修复副本已被其他编辑覆盖；请重新读取最新修订。")
        source_digest = _stage_b_source_digest(source_artifact)
        base_digest = _content_sha256(base_proposal)
        if payload.get("source_digest") != source_digest or payload.get("base_digest") != base_digest:
            raise _conflict_error("原始响应摘要不匹配；请重新读取修复工作区。")
        candidate = payload.get("working_proposal")
        if not isinstance(candidate, Mapping):
            raise _request_error("修复副本必须是对象。")
        candidate = copy.deepcopy(dict(candidate))
        _validate_stage_b_repair_scope(base_proposal, candidate)

        history = list(repair_metadata.get("history", []))
        if len(history) >= 16:
            raise WebApplicationError(
                "COMBAT_SKILLKIT_REPAIR_HISTORY_LIMIT",
                "修复历史已达到 16 个加密修订上限；请先应用当前修订或重新打开新任务。",
                status_code=409,
                stage="generation_repair",
                retryable=False,
            )
        next_repair_revision = current_repair_revision + 1
        repaired_digest = _content_sha256(candidate)
        changed_paths = [
            item["field_path"]
            for item in _json_diff(base_proposal, candidate)
        ]
        reference = self.response_artifact_store.save(
            run_id=run_id,
            stage="skill_mechanics",
            response_contract=COMBAT_SKILLKIT_SKILL_IR_V2,
            structured_output=candidate,
            provider=record.provider,
            model=record.model,
            usage=None,
            finish_reason=None,
        )
        history.append({
            "revision": next_repair_revision,
            "source": "HUMAN_EDIT",
            "artifact_id": reference.artifact_id,
            "digest": repaired_digest,
            "changed_paths": changed_paths[:128],
            "expires_at": reference.expires_at,
        })
        updated_metadata = {
            "schema_version": "combat-skillkit-stage-b-repair/1",
            "status": "DRAFT",
            "revision": next_repair_revision,
            "source_artifact_id": details.get("diagnostic_artifact_id"),
            "source_digest": source_digest,
            "base_digest": base_digest,
            "working_artifact_id": reference.artifact_id,
            "working_digest": repaired_digest,
            "validation_status": "NOT_RUN",
            "history": history,
        }
        updated_error = copy.deepcopy(record.error) if isinstance(record.error, Mapping) else {}
        updated_details = dict(updated_error.get("details", {})) if isinstance(updated_error.get("details"), Mapping) else {}
        updated_details["stage_b_repair"] = updated_metadata
        updated_error["details"] = updated_details
        try:
            with PersistenceUnitOfWork(self.database_path) as unit:
                current = _get_generation_run(unit, run_id)
                if current.revision != expected_run_revision:
                    raise _conflict_error("任务状态已变化；保存的修复副本未应用。")
                unit.combat_skillkit_generation_runs.update(
                    run_id,
                    expected_revision=current.revision,
                    error=updated_error,
                )
        except Exception:
            self.response_artifact_store.delete(reference.artifact_id)
            raise
        return self.get_stage_b_repair_workspace(run_id)

    def validate_stage_b_repair_workspace(
        self,
        run_id: str,
        payload: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Validate the latest encrypted repair revision without changing the kit or Canon."""

        workspace = self.get_stage_b_repair_workspace(run_id)
        if (
            payload.get("run_revision") != workspace["run_revision"]
            or payload.get("repair_revision") != workspace["repair_revision"]
            or payload.get("working_digest") != workspace["working_digest"]
        ):
            raise _conflict_error("修复内容已变化；请保存并重新验证最新修订。")
        if workspace["status"] == "NOT_SAVED":
            raise _conflict_error("请先保存独立的加密修复副本，再运行离线校验。")
        return workspace

    def apply_stage_b_repair_workspace(
        self,
        run_id: str,
        payload: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Apply a user-confirmed, strictly validated Stage B repair and stop before Stage C."""

        if payload.get("confirmed") is not True:
            raise _request_error("应用 Stage B 修复需要明确确认。")
        workspace = self.validate_stage_b_repair_workspace(
            run_id,
            {
                "run_revision": payload.get("expected_run_revision"),
                "repair_revision": payload.get("expected_repair_revision"),
                "working_digest": payload.get("working_digest"),
            },
        )
        if workspace["validation"].get("status") != "STRUCTURE_VALIDATED":
            raise WebApplicationError(
                "COMBAT_SKILLKIT_REPAIR_VALIDATION_FAILED",
                "修复副本未通过严格 Stage B 校验；任务和当前草稿均未改变。",
                status_code=422,
                stage="generation_repair",
                retryable=False,
                details={"field_errors": workspace["validation"].get("field_errors", [])},
            )
        (
            record,
            _details,
            _source_artifact,
            _base_proposal,
            _concept,
            _normalization_operations,
            repair_metadata,
        ) = self._load_stage_b_repair_context(run_id)
        if (
            record.revision != payload.get("expected_run_revision")
            or repair_metadata.get("revision") != payload.get("expected_repair_revision")
            or repair_metadata.get("working_digest") != payload.get("working_digest")
        ):
            raise _conflict_error("修复副本在确认期间发生变化；请重新读取并确认。")
        with PersistenceUnitOfWork(self.database_path) as unit:
            current = _get_generation_run(unit, run_id)
            if current.revision != record.revision:
                raise _conflict_error("任务状态已变化；确认的修复尚未应用。")
            history_status = dict(current.stage_status)
            history_status["skill_mechanics"] = "SUCCEEDED"
            history_status["numeric_constellations"] = "NOT_STARTED"
            history_status["compile"] = "NOT_STARTED"
            history_status["mechanism_validation"] = "NOT_STARTED"
            history_status["human_review"] = "NOT_STARTED"
            updated_error = copy.deepcopy(current.error) if isinstance(current.error, Mapping) else {}
            updated_details = dict(updated_error.get("details", {})) if isinstance(updated_error.get("details"), Mapping) else {}
            updated_repair = dict(repair_metadata)
            updated_repair["status"] = "APPLIED"
            updated_repair["applied_digest"] = workspace["working_digest"]
            updated_repair["applied_at"] = datetime.now(timezone.utc).isoformat()
            updated_details["stage_b_repair"] = updated_repair
            updated_details["offline_replay_status"] = "SUCCEEDED"
            updated_details["offline_replay_reason_code"] = "HUMAN_REPAIR_APPLIED"
            updated_details["offline_replay_provider_call_status"] = "NOT_CALLED"
            updated_details["next_stage"] = "numeric_constellations"
            updated_error.update({
                "code": "COMBAT_SKILLKIT_OFFLINE_REPAIR_APPLIED",
                "stage": "numeric_constellations",
                "reason_code": "HUMAN_REPAIR_APPLIED",
                "message": "用户确认的 Stage B 修复已保存；Stage C 尚未运行。",
                "details": updated_details,
            })
            audits = [*current.audits, {
                "stage": "skill_mechanics",
                "outcome": "OFFLINE_REPAIR_APPLIED",
                "provider": current.provider,
                "model": current.model,
                "response_contract": COMBAT_SKILLKIT_SKILL_IR_V2,
                "provider_call_status": "NOT_CALLED",
                "repair_source": "HUMAN_EDIT",
                "source_artifact_id": workspace["source_artifact_id"],
                "source_digest": workspace["source_digest"],
                "working_artifact_id": workspace["working_artifact_id"],
                "base_digest": workspace["base_digest"],
                "repair_digest": workspace["working_digest"],
                "repair_revision": workspace["repair_revision"],
            }]
            repaired_proposal = workspace["working_proposal"]
            result = unit.combat_skillkit_generation_runs.update(
                run_id,
                expected_revision=current.revision,
                status="FAILED",
                current_stage="numeric_constellations",
                stage_status=history_status,
                skill_proposal=repaired_proposal,
                audits=audits,
                error=updated_error,
                cancel_requested=False,
            )
        return self._generation_run_payload(result)

    def get_stage_c_repair_workspace(self, run_id: str) -> dict[str, Any]:
        """Return a protected, editable numeric proposal without touching earlier stages."""

        (
            record,
            details,
            source_artifact,
            base_proposal,
            targets,
            normalization_operations,
            repair_metadata,
        ) = self._load_stage_c_repair_context(run_id)
        working_artifact_id = repair_metadata.get("working_artifact_id")
        if isinstance(working_artifact_id, str):
            try:
                working_artifact = self.response_artifact_store.load(
                    working_artifact_id,
                    expected_run_id=run_id,
                )
            except StageResponseArtifactError as error:
                raise WebApplicationError(
                    "COMBAT_SKILLKIT_REPAIR_REVISION_UNAVAILABLE",
                    "已保存的加密数值修复修订不可读取；原始响应仍保留。",
                    status_code=409,
                    stage="generation_repair",
                    retryable=False,
                    details={"reason_code": error.reason_code},
                ) from None
            if (
                working_artifact.get("stage") != "numeric_constellations"
                or working_artifact.get("response_contract") != COMBAT_SKILLKIT_NUMERIC_IR_V2
                or working_artifact.get("truncated") is not False
            ):
                raise StageResponseArtifactError("NUMERIC_REPAIR_ARTIFACT_METADATA_INVALID")
            structured = working_artifact.get("structured_output")
            if not isinstance(structured, Mapping):
                raise StageResponseArtifactError("NUMERIC_REPAIR_ARTIFACT_RESPONSE_INVALID")
            working_proposal = copy.deepcopy(dict(structured))
        else:
            working_proposal = copy.deepcopy(base_proposal)

        validation = self._validate_stage_c_repair_proposal(
            record,
            working_proposal,
            targets,
        )
        standard_curve = record.base_kit.get("_numeric_growth_curve_snapshot")
        default_growth_curve_id = (
            str(standard_curve.get("curve_id"))
            if isinstance(standard_curve, Mapping) and isinstance(standard_curve.get("curve_id"), str)
            else None
        )
        revision = repair_metadata.get("revision", 0)
        if isinstance(revision, bool) or not isinstance(revision, int):
            raise StageResponseArtifactError("NUMERIC_REPAIR_REVISION_INVALID")
        source_digest = _stage_b_source_digest(source_artifact)
        base_digest = _content_sha256(base_proposal)
        if (
            repair_metadata.get("source_digest") not in (None, source_digest)
            or repair_metadata.get("base_digest") not in (None, base_digest)
        ):
            raise _conflict_error("Stage C 原始响应来源已变化；请重新加载修复工作区。")
        return {
            "schema_version": "combat-skillkit-stage-c-repair/1",
            "run_id": run_id,
            "stage": "numeric_constellations",
            "status": repair_metadata.get("status", "NOT_SAVED"),
            "run_revision": record.revision,
            "repair_revision": revision,
            "source_artifact_id": details.get("diagnostic_artifact_id"),
            "source_digest": source_digest,
            "base_digest": base_digest,
            "working_artifact_id": working_artifact_id,
            "working_digest": _content_sha256(working_proposal),
            "base_proposal": base_proposal,
            "working_proposal": working_proposal,
            "targets": [
                target.as_prompt_value(default_growth_curve_id=default_growth_curve_id)
                for target in targets
            ],
            "normalization_operations": normalization_operations,
            "diff": _json_diff(base_proposal, working_proposal),
            "change_history": copy.deepcopy(repair_metadata.get("history", [])),
            "validation": validation,
        }

    def save_stage_c_repair_workspace(
        self,
        run_id: str,
        payload: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Save a user-edited numeric response as a separate encrypted revision."""

        (
            record,
            details,
            source_artifact,
            base_proposal,
            _targets,
            _operations,
            repair_metadata,
        ) = self._load_stage_c_repair_context(run_id)
        expected_run_revision = payload.get("expected_run_revision")
        expected_repair_revision = payload.get("expected_repair_revision")
        if (
            isinstance(expected_run_revision, bool)
            or not isinstance(expected_run_revision, int)
            or isinstance(expected_repair_revision, bool)
            or not isinstance(expected_repair_revision, int)
        ):
            raise _request_error("Stage C 修复保存请求缺少有效的版本号。")
        if expected_run_revision != record.revision:
            raise _conflict_error("任务状态已变化；请重新读取 Stage C 修复工作区。")
        revision = repair_metadata.get("revision", 0)
        if isinstance(revision, bool) or not isinstance(revision, int) or expected_repair_revision != revision:
            raise _conflict_error("Stage C 修复副本已被其他编辑覆盖；请重新读取最新修订。")
        source_digest = _stage_b_source_digest(source_artifact)
        base_digest = _content_sha256(base_proposal)
        if payload.get("source_digest") != source_digest or payload.get("base_digest") != base_digest:
            raise _conflict_error("Stage C 原始响应摘要不匹配；请重新读取修复工作区。")
        candidate = payload.get("working_proposal")
        if not isinstance(candidate, Mapping):
            raise _request_error("Stage C 修复内容必须是 JSON 对象。")
        candidate = copy.deepcopy(dict(candidate))
        next_revision = revision + 1
        history = list(repair_metadata.get("history", []))
        if len(history) >= 16:
            raise WebApplicationError(
                "COMBAT_SKILLKIT_REPAIR_HISTORY_LIMIT",
                "Stage C 修复历史已达到 16 个加密修订上限。",
                status_code=409,
                stage="generation_repair",
                retryable=False,
            )
        digest = _content_sha256(candidate)
        reference = self.response_artifact_store.save(
            run_id=run_id,
            stage="numeric_constellations",
            response_contract=COMBAT_SKILLKIT_NUMERIC_IR_V2,
            structured_output=candidate,
            provider=record.provider,
            model=record.model,
            usage=None,
            finish_reason=None,
        )
        history.append({
            "revision": next_revision,
            "source": "HUMAN_EDIT",
            "artifact_id": reference.artifact_id,
            "digest": digest,
            "changed_paths": [item["field_path"] for item in _json_diff(base_proposal, candidate)][:128],
            "expires_at": reference.expires_at,
        })
        metadata = {
            "schema_version": "combat-skillkit-stage-c-repair/1",
            "status": "DRAFT",
            "revision": next_revision,
            "source_artifact_id": details.get("diagnostic_artifact_id"),
            "source_digest": source_digest,
            "base_digest": base_digest,
            "working_artifact_id": reference.artifact_id,
            "working_digest": digest,
            "validation_status": "NOT_RUN",
            "history": history,
        }
        error = copy.deepcopy(record.error) if isinstance(record.error, Mapping) else {}
        error_details = dict(error.get("details", {})) if isinstance(error.get("details"), Mapping) else {}
        error_details["stage_c_repair"] = metadata
        error["details"] = error_details
        try:
            with PersistenceUnitOfWork(self.database_path) as unit:
                current = _get_generation_run(unit, run_id)
                if current.revision != expected_run_revision:
                    raise _conflict_error("任务状态已变化；数值修复副本尚未应用。")
                unit.combat_skillkit_generation_runs.update(
                    run_id,
                    expected_revision=current.revision,
                    error=error,
                )
        except Exception:
            self.response_artifact_store.delete(reference.artifact_id)
            raise
        return self.get_stage_c_repair_workspace(run_id)

    def validate_stage_c_repair_workspace(
        self,
        run_id: str,
        payload: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Run the original strict numeric contract against the saved work copy."""

        workspace = self.get_stage_c_repair_workspace(run_id)
        if (
            payload.get("run_revision") != workspace["run_revision"]
            or payload.get("repair_revision") != workspace["repair_revision"]
            or payload.get("working_digest") != workspace["working_digest"]
        ):
            raise _conflict_error("Stage C 修复内容已变化；请先保存并重新校验。")
        if workspace["status"] == "NOT_SAVED":
            raise _conflict_error("请先保存独立的加密 Stage C 修复副本。")
        return workspace

    def apply_stage_c_repair_workspace(
        self,
        run_id: str,
        payload: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Queue deterministic compilation from a confirmed numeric repair, with no LLM call."""

        if payload.get("confirmed") is not True:
            raise _request_error("应用 Stage C 数值修复需要明确确认。")
        workspace = self.validate_stage_c_repair_workspace(
            run_id,
            {
                "run_revision": payload.get("expected_run_revision"),
                "repair_revision": payload.get("expected_repair_revision"),
                "working_digest": payload.get("working_digest"),
            },
        )
        if workspace["validation"].get("status") != "STRUCTURE_VALIDATED":
            raise WebApplicationError(
                "COMBAT_SKILLKIT_REPAIR_VALIDATION_FAILED",
                "Stage C 数值修复未通过严格校验；任务和当前草稿均未改变。",
                status_code=422,
                stage="generation_repair",
                retryable=False,
                details={"field_errors": workspace["validation"].get("field_errors", [])},
            )
        if not self._generation_capacity.acquire(blocking=False):
            raise WebApplicationError(
                "COMBAT_SKILLKIT_GENERATION_CAPACITY_REACHED",
                "当前已有两项技能组生成任务正在执行；请等待任务结束后再应用数值修复。",
                status_code=429,
                stage="generation_queue",
                retryable=False,
            )
        try:
            (
                record,
                _details,
                _source_artifact,
                _base,
                targets,
                _operations,
                metadata,
            ) = self._load_stage_c_repair_context(run_id)
            if (
                record.revision != payload.get("expected_run_revision")
                or metadata.get("revision") != payload.get("expected_repair_revision")
                or metadata.get("working_digest") != payload.get("working_digest")
            ):
                raise _conflict_error("Stage C 修复在确认期间发生变化；请重新读取并确认。")
            artifact = self.response_artifact_store.load(
                str(metadata.get("working_artifact_id")),
                expected_run_id=run_id,
            )
            candidate = artifact.get("structured_output")
            if not isinstance(candidate, Mapping):
                raise StageResponseArtifactError("NUMERIC_REPAIR_ARTIFACT_RESPONSE_INVALID")
            numeric, _ = normalize_numeric_ir_response(dict(candidate), targets)
            standard_curve = record.base_kit.get("_numeric_growth_curve_snapshot")
            validate_numeric_ir_v2(
                numeric,
                targets,
                standard_growth_curve=standard_curve if isinstance(standard_curve, dict) else None,
            )
            with PersistenceUnitOfWork(self.database_path) as unit:
                current = _get_generation_run(unit, run_id)
                if current.revision != record.revision:
                    raise _conflict_error("任务状态已变化；确认的数值修复尚未应用。")
                stage_status = dict(current.stage_status)
                stage_status["numeric_constellations"] = "SUCCEEDED"
                stage_status["compile"] = "QUEUED"
                stage_status["mechanism_validation"] = "NOT_STARTED"
                stage_status["human_review"] = "NOT_STARTED"
                audit = {
                    "stage": "numeric_constellations",
                    "outcome": "OFFLINE_REPAIR_APPLIED",
                    "provider": current.provider,
                    "model": current.model,
                    "response_contract": COMBAT_SKILLKIT_NUMERIC_IR_V2,
                    "provider_call_status": "NOT_CALLED",
                    "repair_source": "HUMAN_EDIT",
                    "source_artifact_id": workspace["source_artifact_id"],
                    "source_digest": workspace["source_digest"],
                    "base_digest": workspace["base_digest"],
                    "repair_artifact_id": metadata.get("working_artifact_id"),
                    "repair_digest": workspace["working_digest"],
                    "repair_revision": workspace["repair_revision"],
                }
                unit.combat_skillkit_generation_runs.update(
                    run_id,
                    expected_revision=current.revision,
                    status="QUEUED",
                    current_stage="compile",
                    stage_status=stage_status,
                    numeric_proposal=numeric.model_dump(mode="json"),
                    audits=[*current.audits, audit],
                    error=None,
                    cancel_requested=False,
                )
            try:
                self._submit_generation_worker(run_id, None, start_stage="compile")
            except RuntimeError:
                self._generation_capacity.release()
                self._mark_run_failed_before_provider(
                    run_id,
                    stage="compile",
                    code="COMBAT_SKILLKIT_WORKER_UNAVAILABLE",
                    reason_code="GENERATION_WORKER_UNAVAILABLE",
                )
            with PersistenceUnitOfWork(self.database_path) as unit:
                result = unit.combat_skillkit_generation_runs.get(run_id)
            return self._generation_run_payload(result)
        except Exception:
            self._generation_capacity.release()
            raise

    def _load_stage_c_repair_context(self, run_id: str):
        if self.response_artifact_store is None:
            raise WebApplicationError(
                "COMBAT_SKILLKIT_DIAGNOSTIC_STORAGE_UNAVAILABLE",
                "本机没有可用的私有诊断存储，无法创建 Stage C 修复副本。",
                status_code=503,
                stage="generation_repair",
                retryable=False,
            )
        with PersistenceUnitOfWork(self.database_path) as unit:
            record = _get_generation_run(unit, run_id)
        if (
            record.pipeline_version not in {3, _STAGED_PIPELINE_VERSION}
            or record.status != "FAILED"
            or record.current_stage != "numeric_constellations"
            or record.core_proposal is None
            or record.skill_proposal is None
            or record.numeric_proposal is not None
        ):
            raise _conflict_error("只有当前失败于 Stage C 且尚无数值提案的任务可人工修复。")
        error = record.error if isinstance(record.error, Mapping) else {}
        details = error.get("details") if isinstance(error, Mapping) else None
        details = details if isinstance(details, Mapping) else {}
        artifact_id = details.get("diagnostic_artifact_id")
        if not isinstance(artifact_id, str):
            raise WebApplicationError(
                "COMBAT_SKILLKIT_DIAGNOSTIC_ARTIFACT_UNAVAILABLE",
                "此 Stage C 失败没有可读取的加密原始响应。",
                status_code=409,
                stage="generation_repair",
                retryable=False,
                details={"diagnostic_artifact_status": "NOT_SAVED"},
            )
        try:
            source_artifact = self.response_artifact_store.load(
                artifact_id,
                expected_run_id=run_id,
            )
        except StageResponseArtifactError as error:
            raise WebApplicationError(
                "COMBAT_SKILLKIT_REPAIR_SOURCE_UNAVAILABLE",
                "原始加密 Stage C 响应不可读取；没有创建或覆盖修复副本。",
                status_code=409,
                stage="generation_repair",
                retryable=False,
                details={"reason_code": error.reason_code},
            ) from None
        if (
            source_artifact.get("stage") != "numeric_constellations"
            or source_artifact.get("response_contract") != COMBAT_SKILLKIT_NUMERIC_IR_V2
            or source_artifact.get("truncated") is not False
        ):
            raise StageResponseArtifactError("NUMERIC_REPAIR_SOURCE_ARTIFACT_INVALID")
        response = source_artifact.get("structured_output")
        if response is None:
            try:
                response = json.loads(source_artifact.get("raw_response", ""))
            except json.JSONDecodeError:
                raise StageResponseArtifactError("NUMERIC_REPAIR_SOURCE_JSON_INVALID") from None
        if not isinstance(response, Mapping):
            raise StageResponseArtifactError("NUMERIC_REPAIR_SOURCE_ROOT_INVALID")
        concept = concept_ir_from_payload(record.core_proposal)
        mechanics = mechanics_ir_from_payload(record.skill_proposal, concept=concept)
        targets = build_numeric_targets(concept, mechanics)
        normalization_operations: list[str] = []
        try:
            numeric, normalization_operations = normalize_numeric_ir_response(dict(response), targets)
            base_proposal = numeric.model_dump(mode="json")
        except (ValidationError, CreativeIRValidationError):
            base_proposal = copy.deepcopy(dict(response))
        repair_metadata = details.get("stage_c_repair")
        repair_metadata = dict(repair_metadata) if isinstance(repair_metadata, Mapping) else {}
        return (
            record,
            details,
            source_artifact,
            base_proposal,
            targets,
            normalization_operations,
            repair_metadata,
        )

    def _validate_stage_c_repair_proposal(
        self,
        record: Any,
        candidate: Mapping[str, Any],
        targets: list[Any],
    ) -> dict[str, Any]:
        try:
            numeric, _ = normalize_numeric_ir_response(dict(candidate), targets)
            standard_curve = record.base_kit.get("_numeric_growth_curve_snapshot")
            validate_numeric_ir_v2(
                numeric,
                targets,
                standard_growth_curve=standard_curve if isinstance(standard_curve, dict) else None,
            )
        except ValidationError as error:
            return {
                "status": "FAILED",
                "field_errors": _safe_validation_field_errors(error, candidate),
                "execution_status": "NOT_RUN",
            }
        except CreativeIRValidationError as error:
            return {
                "status": "FAILED",
                "field_errors": _safe_creative_ir_field_errors(error, candidate),
                "execution_status": "NOT_RUN",
            }
        return {"status": "STRUCTURE_VALIDATED", "field_errors": [], "execution_status": "NOT_RUN"}

    def _load_stage_b_repair_context(self, run_id: str):
        if self.response_artifact_store is None:
            raise WebApplicationError(
                "COMBAT_SKILLKIT_DIAGNOSTIC_STORAGE_UNAVAILABLE",
                "本机没有可用的私有诊断存储，无法创建修复副本。",
                status_code=503,
                stage="generation_repair",
                retryable=False,
            )
        with PersistenceUnitOfWork(self.database_path) as unit:
            record = _get_generation_run(unit, run_id)
        if (
            record.pipeline_version not in {3, _STAGED_PIPELINE_VERSION}
            or record.status != "FAILED"
            or record.current_stage != "skill_mechanics"
            or record.core_proposal is None
            or record.skill_proposal is not None
        ):
            raise _conflict_error("只有当前失败于 Stage B 且尚无正式 Stage B 提案的任务可人工修复。")
        error = record.error if isinstance(record.error, Mapping) else {}
        details = error.get("details") if isinstance(error, Mapping) else None
        details = details if isinstance(details, Mapping) else {}
        source_artifact_id = details.get("diagnostic_artifact_id")
        if not isinstance(source_artifact_id, str):
            raise WebApplicationError(
                "COMBAT_SKILLKIT_DIAGNOSTIC_ARTIFACT_UNAVAILABLE",
                "此 Stage B 失败没有可读取的加密原始响应。",
                status_code=409,
                stage="generation_repair",
                retryable=False,
                details={"diagnostic_artifact_status": "NOT_SAVED"},
            )
        try:
            source_artifact = self.response_artifact_store.load(
                source_artifact_id,
                expected_run_id=run_id,
            )
        except StageResponseArtifactError as error:
            raise WebApplicationError(
                "COMBAT_SKILLKIT_REPAIR_SOURCE_UNAVAILABLE",
                "原始加密 Stage B 响应不可读取；没有创建或覆盖修复副本。",
                status_code=409,
                stage="generation_repair",
                retryable=False,
                details={"reason_code": error.reason_code},
            ) from None
        if (
            source_artifact.get("stage") != "skill_mechanics"
            or source_artifact.get("response_contract") != COMBAT_SKILLKIT_SKILL_IR_V2
            or source_artifact.get("truncated") is not False
        ):
            raise StageResponseArtifactError("REPAIR_SOURCE_ARTIFACT_INVALID")
        response = source_artifact.get("structured_output")
        if response is None:
            try:
                response = json.loads(source_artifact.get("raw_response", ""))
            except json.JSONDecodeError:
                raise StageResponseArtifactError("REPAIR_SOURCE_JSON_INVALID") from None
        if not isinstance(response, Mapping):
            raise StageResponseArtifactError("REPAIR_SOURCE_ROOT_INVALID")
        concept = concept_ir_from_payload(record.core_proposal)
        base_proposal, operations = normalize_stage_b_response_v2(response, concept)
        repair_metadata = details.get("stage_b_repair")
        repair_metadata = (
            dict(repair_metadata)
            if isinstance(repair_metadata, Mapping)
            else {}
        )
        return (
            record,
            details,
            source_artifact,
            base_proposal,
            concept,
            operations,
            repair_metadata,
        )

    def _validate_stage_b_repair_proposal(
        self,
        concept: CombatSkillKitConceptIRV1 | CombatSkillKitConceptIRV2,
        candidate: Mapping[str, Any],
    ) -> dict[str, Any]:
        try:
            proposal = CombatSkillKitMechanicIRV2.model_validate(candidate)
            validate_mechanics_against_concept(concept, proposal)
        except ValidationError as error:
            feature_binding_review = _feature_binding_repair_review_from_payload(candidate)
            shared_bindings = any(item["shared_operation"] for item in feature_binding_review)
            return {
                "status": "FAILED",
                "field_errors": _safe_validation_field_errors(error, candidate),
                "execution_status": "NOT_RUN",
                "feature_coverage_status": "GAP" if shared_bindings else "NOT_RUN",
                "feature_coverage_note": (
                    "共享操作尚无各自的正向验收行为与可区分事件轨迹；当前保持 GAP。"
                    if shared_bindings
                    else "Stage B 未通过结构校验，机制场景尚未运行。"
                ),
                "feature_binding_review": feature_binding_review,
                "capability_gaps": _safe_repair_capability_gaps(candidate),
            }
        except CreativeIRValidationError as error:
            return {
                "status": "FAILED",
                "field_errors": _safe_creative_ir_field_errors(error, candidate),
                "execution_status": "NOT_RUN",
                "feature_coverage_status": "GAP",
                "feature_coverage_note": "Stage B 引用校验未通过，机制场景尚未运行。",
                "feature_binding_review": _feature_binding_repair_review_from_payload(candidate),
                "capability_gaps": _safe_repair_capability_gaps(candidate),
            }
        support = proposal.skills["support"]
        support_actions = [
            *support.actions,
            *(action for mode in support.modes for action in mode.actions),
        ]
        support_field_errors: list[dict[str, str]] = []
        if support.input_type != "support_switch":
            support_field_errors.append({
                "field_path": "skills.support.input_type",
                "error_type": "support_trigger_contract",
                "rule_code": "SUPPORT_SWITCH_INPUT_REQUIRED",
                "message": "Support 必须由支援切入身份触发，不能与普通换人或属性反应混为一类。",
            })
        if not any(action.machine_event == "legal_support_switch" for action in support_actions):
            support_field_errors.append({
                "field_path": "skills.support.actions",
                "error_type": "support_trigger_contract",
                "rule_code": "SUPPORT_LEGAL_SWITCH_EVENT_REQUIRED",
                "message": "Support 至少需要一个合法支援切换事件；普通换人和反应事件不会替代它。",
            })
        if support_field_errors:
            return {
                "status": "FAILED",
                "field_errors": support_field_errors,
                "execution_status": "NOT_RUN",
            }
        program = proposal.mechanic_program
        feature_bindings = _feature_binding_repair_review(program)
        shared_bindings = any(item["shared_operation"] for item in feature_bindings)
        return {
            "status": "STRUCTURE_VALIDATED",
            "field_errors": [],
            "execution_status": "NOT_RUN",
            "feature_coverage_status": "GAP" if shared_bindings else "NOT_RUN",
            "feature_binding_review": feature_bindings,
            "feature_coverage_note": (
                "共享操作只通过结构检查；需要不同的正向验收行为和不同的实际事件轨迹后才能验证覆盖。"
                if shared_bindings
                else "此处只完成结构检查；机制覆盖需要后续运行具体场景。"
            ),
            "support_boundary_check": {
                "status": "STRUCTURE_VALIDATED",
                "input_type": "support_switch",
                "legal_support_switch_event_present": True,
                "ordinary_switch_auto_trigger": False,
                "reaction_trigger_used": False,
                "execution_status": "NOT_RUN",
            },
            "capability_gaps": [
                {
                    "gap_id": gap.gap_id,
                    "feature_id": gap.feature_id,
                    "field_path": gap.field_path,
                    "requires_human_input": gap.requires_human_input,
                }
                for gap in (program.capability_gaps if program is not None else [])
            ],
        }

    def _record_artifact_replay_failure(
        self,
        run_id: str,
        reason_code: str,
        *,
        field_errors: list[dict[str, str]] | None = None,
        field_paths: list[str] | None = None,
        normalization_operations: list[dict[str, str]] | None = None,
        resolved_field_paths: list[str] | None = None,
    ) -> None:
        with PersistenceUnitOfWork(self.database_path) as unit:
            record = _get_generation_run(unit, run_id)
            error = copy.deepcopy(record.error) if isinstance(record.error, dict) else {}
            details = dict(error.get("details", {})) if isinstance(error.get("details"), Mapping) else {}
            details["offline_replay_status"] = "FAILED"
            details["offline_replay_reason_code"] = reason_code
            details["offline_replay_provider_call_status"] = "NOT_CALLED"
            if field_errors is not None:
                details["field_errors"] = field_errors
            if field_paths is not None:
                details["field_paths"] = field_paths
            if normalization_operations is not None:
                details["normalization_operations"] = normalization_operations
            if resolved_field_paths is not None:
                details["resolved_field_paths"] = resolved_field_paths
            error["details"] = details
            unit.combat_skillkit_generation_runs.update(
                run_id,
                expected_revision=record.revision,
                error=error,
            )

    def _generation_run_payload(self, run: Any) -> dict[str, Any]:
        # COMPAT: old failed attempts kept their body only in the encrypted
        # artifact. Hydrate a response copy; a GET must never rewrite history.
        run = SimpleNamespace(**{**vars(run), 'audits': copy.deepcopy(run.audits)})
        for audit in reversed(run.audits):
            if not isinstance(audit, dict) or audit.get('stage') != 'authoring_numeric' or audit.get('proposal_scope') != 'numbers':
                continue
            if audit.get('proposal_rejected') or audit.get('proposal_resolved') or audit.get('proposal_applied'):
                continue
            if audit.get('outcome') == 'FAILED' and not audit.get('proposal_payload') and audit.get('diagnostic_artifact_id') and self.response_artifact_store is not None:
                try:
                    artifact = self.response_artifact_store.load(audit['diagnostic_artifact_id'], expected_run_id=run.run_id, preserve_expired=True, allow_expired=True)
                    raw = artifact.get('structured_output') or json.loads(artifact['raw_response'])
                    if isinstance(raw, Mapping) and raw.get('schema_version') == COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2:
                        proposal_response = CombatAuthoringNumericProposalIRV2.model_validate(raw)
                        numeric = proposal_response.numeric_ir()
                        audit['proposal_design_basis'] = proposal_response.design_basis.model_dump(mode='json')
                    else:
                        numeric = CombatAuthoringNumericIRV1.model_validate(raw)
                    if not numeric.constellations and not numeric.rotations:
                        audit['proposal_payload'] = numeric.model_dump(mode='json')
                except (StageResponseArtifactError, ValueError, KeyError) as error:
                    audit['numeric_review_unavailable'] = type(error).__name__
            break
        artifact_status = None
        error = run.error if isinstance(run.error, Mapping) else {}
        details = error.get("details") if isinstance(error, Mapping) else None
        artifact_id = details.get("diagnostic_artifact_id") if isinstance(details, Mapping) else None
        stored_status = details.get("diagnostic_artifact_status") if isinstance(details, Mapping) else None
        if stored_status in {"DELETED", "UNAVAILABLE", "STORE_FAILED", "NOT_SAVED"}:
            artifact_status = stored_status
        elif isinstance(artifact_id, str):
            artifact_status = (
                self.response_artifact_store.status(artifact_id, preserve_expired=True)
                if self.response_artifact_store is not None
                else "UNAVAILABLE"
            )
        elif error and error.get("stage") in {
            "core_concept", "skill_mechanics", "numeric_constellations"
        }:
            artifact_status = "NOT_SAVED"
        authoring_draft = None
        has_pending_authoring_body = any(
            isinstance(item, Mapping)
            and item.get("stage") in {"authoring_skill", "authoring_numeric", "authoring_name"}
            and item.get("attempt_state") == "COMPLETED"
            and (item.get("outcome") == "SUCCEEDED" or (item.get('stage') == 'authoring_numeric' and item.get('proposal_scope') == 'numbers'))
            and item.get("proposal_applied") is not True
            and item.get("proposal_rejected") is not True
            and isinstance(item.get("proposal_payload"), Mapping)
            for item in run.audits
        )
        if has_pending_authoring_body:
            authoring_draft = self.get_authoring_draft(run.run_id)
        return _generation_run_payload(
            run,
            diagnostic_artifact_status=artifact_status,
            authoring_draft=authoring_draft,
        )

    def _submit_generation_worker(
        self,
        run_id: str,
        provider: Any,
        *,
        start_stage: str,
    ) -> Future[None]:
        future = self._generation_executor.submit(
            self._run_staged_generation,
            run_id,
            provider,
            start_stage=start_stage,
        )
        future.add_done_callback(lambda _future: self._generation_capacity.release())
        return future

    def _prepare_staged_generation(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        character_id = payload.get("character_id")
        brief = payload.get("brief")
        scope = payload.get("scope")
        workflow_mode = payload.get("workflow_mode", "legacy_full")
        if not isinstance(character_id, str) or not _SAFE_CHARACTER_ID.fullmatch(character_id):
            raise _request_error("AI 设计需要合法的角色 ID。")
        if not isinstance(brief, str) or not brief.strip():
            raise _request_error("AI 设计需要非空需求。")
        if len(brief) > _MAX_BRIEF_CHARACTERS:
            raise _request_error("完整技能组需求过长，请压缩到 12,000 个字符以内后再生成。")
        if scope != ["all"]:
            raise _request_error("分阶段生成仅接受完整技能组范围。")
        if not isinstance(workflow_mode, str) or workflow_mode not in {"legacy_full", "product_workbench_vnext"}:
            raise _request_error("创作流程类型不正确。")
        try:
            world_character = self.world.get_character(character_id)
            current_kit = world_character.kit
            character_context = copy.deepcopy(world_character.context)
            source_fingerprint = world_character.source_fingerprint
            display_name = world_character.display_name
        except CombatWorldError as error:
            supplied_kit = payload.get("current_kit")
            if not isinstance(supplied_kit, Mapping):
                raise _world_error(error) from error
            parsed_kit = _validate_kit(supplied_kit)
            if (
                parsed_kit.character_id != character_id
                or parsed_kit.source_world != "new_character"
                or not character_id.startswith("combat_candidate_")
                or "未找到" not in str(error)
            ):
                raise _request_error("AI 设计的角色 ID 或来源不匹配。")
            current_kit = parsed_kit.model_dump(mode="json")
            character_context = payload.get("character_context", {})
            if not isinstance(character_context, Mapping):
                raise _request_error("新角色上下文必须是 JSON 对象。")
            character_context = {
                key: copy.deepcopy(value)
                for key, value in character_context.items()
                if key not in {
                    _CONTEXT_BUDGET_METADATA_KEY,
                    _PROFILE_CONTEXT_METADATA_KEY,
                    _PRIVATE_PROFILE_DOCUMENT_KEY,
                }
            }
            source_fingerprint = parsed_kit.source_fingerprint
            display_name = parsed_kit.display_name
        is_new_character = current_kit.get("source_world") == "new_character"
        if is_new_character:
            private_profile_metadata = LocalCharacterProfileGuide.unavailable_result(
                "NOT_APPLICABLE"
            )
        else:
            private_profile_metadata = self._read_private_profile_document(character_id)
        character_context = copy.deepcopy(dict(character_context))
        character_context[_PRIVATE_PROFILE_DOCUMENT_KEY] = (
            LocalCharacterProfileGuide.metadata_only(private_profile_metadata)
        )
        character_context[_PROFILE_CONTEXT_METADATA_KEY] = _character_profile_version(
            character_id,
            character_context,
        )
        growth_curve_reader = getattr(self.world, "standard_skill_growth_curve", None)
        if callable(growth_curve_reader):
            try:
                growth_curve = growth_curve_reader(
                    None if character_id.startswith("combat_candidate_") else character_id
                )
            except CombatWorldError as error:
                raise _world_error(error) from error
            if growth_curve is not None:
                current_kit = copy.deepcopy(dict(current_kit))
                current_kit["_numeric_growth_curve_snapshot"] = growth_curve
        compact_context = _compact_character_context(character_context)
        return {
            "character_id": character_id,
            "display_name": display_name,
            "brief": brief.strip(),
            "current_kit": current_kit,
            "character_context": compact_context,
            "source_fingerprint": source_fingerprint,
            "workflow_mode": workflow_mode,
        }

    def _refresh_growth_curve_snapshot(self, run: Any) -> dict[str, Any]:
        base_kit = copy.deepcopy(run.base_kit)
        if isinstance(base_kit.get("_numeric_growth_curve_snapshot"), Mapping):
            return base_kit
        reader = getattr(self.world, "standard_skill_growth_curve", None)
        if not callable(reader):
            return base_kit
        try:
            current = self.world.get_character(run.character_id)
        except CombatWorldError:
            return base_kit
        if current.source_fingerprint != run.source_fingerprint:
            return base_kit
        try:
            snapshot = reader(run.character_id)
        except CombatWorldError as error:
            raise _world_error(error) from error
        if snapshot is not None:
            base_kit["_numeric_growth_curve_snapshot"] = snapshot
        return base_kit

    def _run_staged_generation(
        self,
        run_id: str,
        provider: Any,
        *,
        start_stage: str,
    ) -> None:
        try:
            run = self._load_generation_run(run_id)
            if run.cancel_requested:
                self._finish_generation_cancelled(run_id, provider_call_status="NOT_CALLED")
                return
            if run.pipeline_version not in {3, _STAGED_PIPELINE_VERSION}:
                raise WebApplicationError(
                    "COMBAT_SKILLKIT_PIPELINE_VERSION_UNSUPPORTED",
                    "这是旧版生成任务；原结果仍可查看，但不能用新版契约恢复。",
                    status_code=409,
                    stage="generation_resume",
                    retryable=False,
                )

            model = None if start_stage == "compile" else self._build_model(provider)
            if start_stage == "core_concept":
                concept = self._generate_concept_stage(run, model)
                if concept is None:
                    return
                run = self._load_generation_run(run_id)
                if run.cancel_requested:
                    self._finish_generation_cancelled(run_id, provider_call_status="NOT_CALLED")
                    return
            else:
                if run.core_proposal is None:
                    raise _resume_state_error("已保存的核心玩法阶段不存在。")
                concept = concept_ir_from_payload(run.core_proposal)

            if start_stage in {"core_concept", "skill_mechanics"}:
                run = self._load_generation_run(run_id)
                if run.cancel_requested:
                    self._finish_generation_cancelled(run_id, provider_call_status="NOT_CALLED")
                    return
                mechanics = self._generate_skill_stage(run, model, concept)
                if mechanics is None:
                    return
                run = self._load_generation_run(run_id)
                if run.cancel_requested:
                    self._finish_generation_cancelled(run_id, provider_call_status="NOT_CALLED")
                    return
                if _PRODUCT_WORKBENCH_SCOPE in run.scope:
                    # The user-facing skills operation ends here. Constellations
                    # and numeric design are separately authorized draft actions.
                    return
            else:
                if run.skill_proposal is None:
                    raise _resume_state_error("已保存的技能机制阶段不存在。")
                mechanics = mechanics_ir_from_payload(run.skill_proposal, concept=concept)

            if start_stage in {"core_concept", "skill_mechanics", "numeric_constellations"}:
                run = self._load_generation_run(run_id)
                if run.cancel_requested:
                    self._finish_generation_cancelled(run_id, provider_call_status="NOT_CALLED")
                    return
                numeric = self._generate_numeric_constellation_stage(run, model, concept, mechanics)
                if numeric is None:
                    return
                run = self._load_generation_run(run_id)
                if run.cancel_requested:
                    self._finish_generation_cancelled(run_id, provider_call_status="NOT_CALLED")
                    return
            else:
                if run.numeric_proposal is None:
                    raise _resume_state_error("已保存的数值与命座阶段不存在。")
                numeric = numeric_ir_from_payload(run.numeric_proposal)
            self._compile_generation_run(run_id, concept, mechanics, numeric)
        except _StagedGenerationFailure as failure:
            self._persist_stage_failure(run_id, failure)
        except _AutoRepairAlreadyReserved:
            # The first worker owns the already-persisted repair reservation.
            return
        except PersistenceWriteConflictError:
            run = self._load_generation_run(run_id)
            if run.status in {"SUCCEEDED", "FAILED", "CANCELLED"}:
                return
            if run.cancel_requested:
                self._finish_generation_cancelled(
                    run_id,
                    provider_call_status=(
                        "UNKNOWN"
                        if run.current_stage in {"core_concept", "skill_mechanics", "numeric_constellations"}
                        else "NOT_CALLED"
                    ),
                )
                return
            self._persist_run_failure(
                run_id,
                stage=run.current_stage,
                code="COMBAT_SKILLKIT_RUN_UPDATE_CONFLICT",
                message="生成状态在并发更新期间发生变化；没有将冲突结果标为成功。",
                details={"provider_call_status": "UNKNOWN", "reason_code": "RUN_REVISION_CONFLICT"},
                reason_code="RUN_REVISION_CONFLICT",
            )
        except WebApplicationError as error:
            self._persist_run_failure(
                run_id,
                stage=error.stage or "generation",
                code=error.code,
                message=error.message,
                details=error.details,
                reason_code=(
                    error.details.get("reason_code")
                    if isinstance(error.details, Mapping)
                    else "GENERATION_STAGE_FAILED"
                ),
            )
        except Exception as error:
            run = self._load_generation_run(run_id)
            provider_call_status = (
                "NOT_CALLED"
                if run.current_stage in {"compile", "mechanism_validation", "human_review"}
                else "UNKNOWN"
            )
            self._persist_run_failure(
                run_id,
                stage=run.current_stage,
                code="COMBAT_SKILLKIT_GENERATION_INTERNAL_ERROR",
                message="技能组生成在内部阶段失败；已完成阶段仍保留，系统没有自动重试。",
                details={
                    "exception_type": type(error).__name__,
                    "reason_code": "STAGED_GENERATION_INTERNAL_ERROR",
                    "provider_call_status": provider_call_status,
                },
                reason_code="STAGED_GENERATION_INTERNAL_ERROR",
            )

    def _generate_stage_with_auto_repair(
        self,
        run: Any,
        model: Any,
        stage: str,
        prompt: AgentPrompt,
        validator: Callable[[Any], tuple[Any, dict[str, Any]]],
    ) -> tuple[Any, dict[str, Any]]:
        """Validate one provider result and allow exactly one authorized repair call."""

        try:
            turn = self._invoke_stage(model, prompt, stage, run.provider, run.model, run=run)
            self._set_stage_status(run.run_id, stage, "VALIDATING")
            return validator(turn)
        except _StagedGenerationFailure as initial_failure:
            if not _auto_repair_eligible(initial_failure):
                if run.pipeline_version >= _AUTO_REPAIR_PIPELINE_VERSION:
                    initial_failure.details.update({
                        "automatic_repair_status": "NOT_ATTEMPTED",
                        "automatic_repair_reason": "PROVIDER_OR_INTERNAL_FAILURE_NOT_REPAIRABLE",
                    })
                raise
            if run.pipeline_version < _AUTO_REPAIR_PIPELINE_VERSION:
                initial_failure.details.update({
                    "automatic_repair_status": "NOT_ATTEMPTED",
                    "automatic_repair_reason": "LEGACY_RUN_NOT_AUTHORIZED",
                })
                raise
            if not self._repair_artifact_is_available(initial_failure, run.run_id):
                initial_failure.details.update({
                    "automatic_repair_status": "NOT_ATTEMPTED",
                    "automatic_repair_reason": "ENCRYPTED_RESPONSE_UNAVAILABLE",
                })
                raise

            try:
                repair_prompt = self._build_auto_repair_prompt(
                    run,
                    prompt,
                    stage,
                    initial_failure,
                )
            except StageResponseArtifactError as error:
                initial_failure.details.update({
                    "automatic_repair_status": "NOT_ATTEMPTED",
                    "automatic_repair_reason": error.reason_code,
                })
                raise initial_failure from None
            repair_attempt_id, reserve_reason = self._reserve_auto_repair(
                run.run_id,
                stage,
                initial_failure.audit,
                prompt.response_format,
                repair_reason=initial_failure.reason_code,
            )
            if reserve_reason == "REPAIR_ALREADY_RESERVED":
                raise _AutoRepairAlreadyReserved()
            if repair_attempt_id is None:
                initial_failure.details.update({
                    "automatic_repair_status": "NOT_ATTEMPTED",
                    "automatic_repair_reason": reserve_reason,
                })
                if reserve_reason in {"CANCELLED_BEFORE_REPAIR", "CALL_BUDGET_EXHAUSTED"}:
                    initial_failure.audit = None
                if reserve_reason == "CANCELLED_BEFORE_REPAIR":
                    initial_failure.details["provider_call_status"] = "RESPONSE_RECEIVED"
                raise

            # The initial failure and a repair reservation are durable before
            # the second provider call. A restarted process cannot repeat it.
            initial_failure.audit = None
            try:
                repair_turn = self._invoke_stage(
                    model,
                    repair_prompt,
                    stage,
                    run.provider,
                    run.model,
                    run=self._load_generation_run(run.run_id),
                )
                self._set_stage_status(run.run_id, stage, "REVALIDATING")
                repaired_value, repair_audit = validator(repair_turn)
                repaired_payload = _validated_payload(repaired_value)
                scope_violations = _repair_scope_violation_paths(
                    stage,
                    initial_failure.repair_candidate,
                    repaired_payload,
                    initial_failure.details,
                )
                if scope_violations:
                    artifact = self._save_stage_response_artifact(
                        run,
                        stage,
                        prompt.response_format,
                        structured_output=repair_turn.structured_output,
                        raw_response=repair_turn.text,
                        audit=repair_audit,
                    )
                    scope_audit = {
                        **repair_audit,
                        "outcome": "FAILED",
                        "validation_result": "FAIL",
                        "final_status": "REJECTED",
                        "repair_reason": "AUTO_REPAIR_MODIFIED_VALID_CONTENT",
                    }
                    raise _StagedGenerationFailure(
                        code="COMBAT_SKILLKIT_AUTO_REPAIR_SCOPE_VIOLATION",
                        message="自动纠错修改了与校验错误无关的有效内容；结果已拒绝，原始阶段内容仍保留。",
                        stage=stage,
                        reason_code="AUTO_REPAIR_MODIFIED_VALID_CONTENT",
                        details={
                            "failure_category": "repair_scope",
                            "failure_stage": stage,
                            "response_contract": prompt.response_format,
                            "reason_code": "AUTO_REPAIR_MODIFIED_VALID_CONTENT",
                            "provider_call_status": repair_audit.get("provider_call_status", "UNKNOWN"),
                            "field_paths": scope_violations,
                            "field_errors": [
                                {
                                    "field_path": path,
                                    "error_type": "repair_scope_violation",
                                    "rule_code": "VALID_CONTENT_CHANGED",
                                    "message": "纠错结果改动了未被校验错误指向的有效字段。",
                                    "expected_type": "原提案中的有效内容保持不变",
                                    "actual_type": "不同内容",
                                    "repair_guidance": "仅修改字段错误和必须联动的引用，不要重写其他已通过校验的设计。",
                                }
                                for path in scope_violations
                            ],
                            **dict(artifact),
                        },
                        audit=scope_audit,
                    )
                artifact = self._save_stage_response_artifact(
                    run,
                    stage,
                    prompt.response_format,
                    structured_output=repair_turn.structured_output,
                    raw_response=repair_turn.text,
                    audit=repair_audit,
                )
                repair_audit.update({
                    "attempt_id": repair_attempt_id,
                    "attempt_kind": "AI_REPAIR",
                    "attempt_index": 2,
                    "attempt_state": "COMPLETED",
                    "repair_reason": initial_failure.reason_code,
                    "validation_result": "PASS",
                    "final_status": "ACCEPTED",
                    "automatic_repair_status": "SUCCEEDED",
                    **_artifact_audit_reference(artifact),
                })
                self._complete_auto_repair_attempt(
                    run.run_id,
                    repair_attempt_id,
                    repair_audit,
                )
                return repaired_value, repair_audit
            except _StagedGenerationFailure as repair_failure:
                repair_validation_failed = (
                    _auto_repair_eligible(repair_failure)
                    or repair_failure.details.get("failure_category") == "repair_scope"
                )
                repair_audit = repair_failure.audit or {
                    "stage": stage,
                    "outcome": "FAILED",
                    "provider": run.provider,
                    "model": run.model,
                    "response_contract": prompt.response_format,
                    "provider_call_status": "UNKNOWN",
                    "usage": None,
                }
                repair_audit.update({
                    "attempt_id": repair_attempt_id,
                    "attempt_kind": "AI_REPAIR",
                    "attempt_index": 2,
                    "attempt_state": "COMPLETED",
                    "repair_reason": initial_failure.reason_code,
                    "validation_result": "FAIL" if repair_validation_failed else "NOT_RUN",
                    "final_status": "REJECTED" if repair_validation_failed else "FAILED",
                    "automatic_repair_status": "FAILED",
                })
                self._complete_auto_repair_attempt(
                    run.run_id,
                    repair_attempt_id,
                    repair_audit,
                )
                initial_failure.details["automatic_repair_status"] = "FAILED"
                initial_failure.details["automatic_repair_attempts"] = 1
                for field_error in initial_failure.details.get("field_errors", []):
                    if isinstance(field_error, dict):
                        field_error["automatic_repair"] = "ATTEMPTED_FAILED"
                initial_failure.details["repair_failure"] = {
                    "code": repair_failure.code,
                    "reason_code": repair_failure.reason_code,
                    "failure_category": repair_failure.details.get("failure_category"),
                    "response_contract": repair_failure.details.get("response_contract"),
                    "field_errors": repair_failure.details.get("field_errors", []),
                    "field_paths": repair_failure.details.get("field_paths", []),
                    "provider_call_status": repair_failure.details.get("provider_call_status"),
                    "usage": repair_failure.details.get("usage"),
                    "diagnostic_artifact_id": repair_failure.details.get("diagnostic_artifact_id"),
                    "diagnostic_artifact_status": repair_failure.details.get(
                        "diagnostic_artifact_status"
                    ),
                }
                original_artifact_id = initial_failure.details.get("diagnostic_artifact_id")
                if original_artifact_id:
                    initial_failure.details["source_artifact_id"] = original_artifact_id
                if repair_failure.details.get("diagnostic_artifact_id"):
                    initial_failure.details["diagnostic_artifact_id"] = repair_failure.details[
                        "diagnostic_artifact_id"
                    ]
                    initial_failure.details["diagnostic_artifact_status"] = repair_failure.details.get(
                        "diagnostic_artifact_status"
                    )
                repair_field_errors = repair_failure.details.get("field_errors")
                if isinstance(repair_field_errors, list) and repair_field_errors:
                    for field_error in repair_field_errors:
                        if isinstance(field_error, dict):
                            field_error["automatic_repair"] = "ATTEMPTED_FAILED"
                    initial_failure.details["repair_field_errors"] = repair_field_errors
                elif isinstance(repair_failure.details.get("field_paths"), list):
                    initial_failure.details["repair_field_errors"] = [
                        {
                            "field_path": path,
                            "error_type": "repair_scope_violation",
                            "rule_code": "VALID_CONTENT_CHANGED",
                            "message": "纠错结果改动了未被校验错误指向的有效字段。",
                            "expected_type": "原提案中的有效内容保持不变",
                            "actual_type": "不同内容",
                            "automatic_repair": "ATTEMPTED_FAILED",
                        }
                        for path in repair_failure.details["field_paths"]
                        if isinstance(path, str)
                    ]
                initial_failure.message = (
                    "首次提案未通过严格校验；系统已自动纠错一次，但纠错结果仍未通过校验。"
                    "已完成阶段仍保留，当前草稿和正式 Canon 均未修改。"
                )
                raise initial_failure from None
            except Exception as error:
                internal_audit = {
                    "stage": stage,
                    "outcome": "FAILED",
                    "provider": run.provider,
                    "model": run.model,
                    "response_contract": prompt.response_format,
                    "provider_call_status": "UNKNOWN",
                    "usage": None,
                    "attempt_id": repair_attempt_id,
                    "attempt_kind": "AI_REPAIR",
                    "attempt_index": 2,
                    "attempt_state": "COMPLETED",
                    "repair_reason": initial_failure.reason_code,
                    "validation_result": "NOT_RUN",
                    "final_status": "FAILED",
                    "automatic_repair_status": "FAILED",
                    "reason_code": "AUTO_REPAIR_INTERNAL_ERROR",
                }
                self._complete_auto_repair_attempt(
                    run.run_id,
                    repair_attempt_id,
                    internal_audit,
                )
                initial_failure.details["automatic_repair_status"] = "FAILED"
                initial_failure.details["automatic_repair_reason"] = "AUTO_REPAIR_INTERNAL_ERROR"
                initial_failure.details["repair_exception_type"] = type(error).__name__
                initial_failure.details["repair_failure"] = {
                    "code": "COMBAT_SKILLKIT_AUTO_REPAIR_INTERNAL_ERROR",
                    "reason_code": "AUTO_REPAIR_INTERNAL_ERROR",
                    "exception_type": type(error).__name__,
                    "field_errors": [],
                    "field_paths": [],
                    "provider_call_status": "UNKNOWN",
                    "usage": None,
                }
                for field_error in initial_failure.details.get("field_errors", []):
                    if isinstance(field_error, dict):
                        field_error["automatic_repair"] = "ATTEMPTED_FAILED"
                initial_failure.message = (
                    "首次提案未通过校验，自动纠错在内部验证阶段异常终止；"
                    "已完成阶段仍保留，没有继续调用模型。"
                )
                raise initial_failure from None

    def _repair_artifact_is_available(
        self,
        failure: _StagedGenerationFailure,
        run_id: str,
    ) -> bool:
        if self.response_artifact_store is None:
            return False
        details = failure.details
        artifact_id = details.get("diagnostic_artifact_id")
        if not isinstance(artifact_id, str):
            return False
        try:
            self.response_artifact_store.load(artifact_id, expected_run_id=run_id)
        except StageResponseArtifactError:
            return False
        return True

    def _build_auto_repair_prompt(
        self,
        run: Any,
        original_prompt: AgentPrompt,
        stage: str,
        failure: _StagedGenerationFailure,
    ) -> AgentPrompt:
        """Build a targeted repair request from encrypted output and safe errors."""

        if self.response_artifact_store is None:
            raise StageResponseArtifactError("AUTO_REPAIR_ARTIFACT_STORE_UNAVAILABLE")
        artifact_id = failure.details.get("diagnostic_artifact_id")
        if not isinstance(artifact_id, str):
            raise StageResponseArtifactError("AUTO_REPAIR_ARTIFACT_REFERENCE_MISSING")
        artifact = self.response_artifact_store.load(artifact_id, expected_run_id=run.run_id)
        original_output = artifact.get("structured_output")
        if original_output is None:
            original_output = artifact.get("raw_response")
        normalized_candidate = failure.repair_candidate
        if normalized_candidate is None and isinstance(original_output, Mapping):
            normalized_candidate = dict(original_output)
        validation_errors = failure.details.get("field_errors", [])
        if not isinstance(validation_errors, list) or not validation_errors:
            validation_errors = [_response_format_repair_error(failure)]
        fixed_outputs: dict[str, Any] = {}
        if stage != "core_concept" and run.core_proposal is not None:
            fixed_outputs["core_concept"] = run.core_proposal
        if stage == "numeric_constellations" and run.skill_proposal is not None:
            fixed_outputs["skill_mechanics"] = run.skill_proposal
        repair_payload = {
            "schema_version": "combat-skillkit-stage-repair/1.0",
            "stage": stage,
            "response_contract": original_prompt.response_format,
            "user_requirements_for_this_character": run.brief,
            "fixed_successful_stages": fixed_outputs,
            "original_model_output": original_output,
            "validation_errors": validation_errors,
            "validation_paths": failure.details.get("field_paths", []),
            "failure_code": failure.code,
            "failure_reason_code": failure.reason_code,
            "repair_instructions": [
                "这是已有设计的定点纠错，不是重新设计角色。",
                "返回当前阶段完整且符合 response_contract 的 JSON 对象。",
                "保留所有通过校验的技能、核心资源、状态、合法引用和玩法创意。",
                "自行补齐缺失的必需设计，不要求用户填写 Schema 或机制字段。",
                "不得用删除复杂机制、空白模板或占位技能规避错误。",
                "共享 Feature 操作必须各自给出不同的验收预期；不得声称已经存在尚未产生的事件轨迹。",
                "未知机制仍应保留设计意图；不要为了通过结构校验而宣称机制已验证。",
                "只修反馈指出的字段及机制前置条件错误；不得丢弃有效设计或扩大修改范围。",
            ],
        }
        if normalized_candidate is not None and normalized_candidate != original_output:
            repair_payload["deterministically_normalized_candidate"] = normalized_candidate
        if stage == "skill_mechanics" and isinstance(normalized_candidate, Mapping):
            concept = concept_ir_from_payload(run.core_proposal)
            if original_prompt.response_format == COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1:
                repair_payload["mechanic_contract"] = stage_b_mechanic_intent_contract(concept)
                repair_payload["field_repairs"] = _stage_b_intent_field_repair_feedback(
                    normalized_candidate, validation_errors, concept
                )
                repair_payload["repair_instructions"].extend([
                    "按 field_repairs 的 timing_intent、namespace 类型和依赖关系修复，不要输出 machine_event/reference_id。",
                    "保留所有合法的原动作和 Stage A 绑定；如核心设计无可执行实现，保留创意并明确表示 Runtime GAP。",
                ])
            else:
                repair_payload["mechanic_contract"] = stage_b_mechanic_contract(concept)
            # Actual values belong only in this in-memory Provider request and
            # encrypted response artifact, never the public/safe error record.
            if original_prompt.response_format != COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1:
                repair_payload["field_repairs"] = _stage_b_field_repair_feedback(
                    normalized_candidate, validation_errors, concept
                )
                repair_payload["repair_instructions"].extend([
                    "按 field_repairs 的实际值、规则及合法组合定点修复；保留已合法的动作与固定 Stage A。",
                    "资源绑定冲突应在原有核心意图内设计合法触发路径；不得改写 Stage A、删除机制、任意换 kind 或置 null。",
                    "缺少状态来源或消费条件属于语义缺陷；不能用格式归一化自动补造机制。无法合法修复应明确失败。",
                ])
        encoded = json.dumps(repair_payload, ensure_ascii=False, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > 300_000:
            raise StageResponseArtifactError("AUTO_REPAIR_PROMPT_TOO_LARGE")
        authoring_payload = dict(original_prompt.authoring_payload or {})
        authoring_payload["bounded_stage_repair"] = repair_payload
        return replace(
            original_prompt,
            system_contract=(
                original_prompt.system_contract
                + " 这次调用只修复既有阶段输出，保留已正确的设计；仅按字段级校验反馈修改。"
            ),
            messages=(
                *original_prompt.messages,
                ConversationMessage(
                    "user",
                    "请按 bounded_stage_repair 修复当前阶段，返回完整的契约对象。",
                ),
            ),
            session_id=f"{original_prompt.session_id}-auto-repair",
            turn_number=original_prompt.turn_number + 1,
            authoring_payload=authoring_payload,
            invocation_purpose=f"{original_prompt.invocation_purpose}_repair",
            # Repair uses exactly the original per-stage output budget.
            max_output_tokens=original_prompt.max_output_tokens,
        )

    def _reserve_auto_repair(
        self,
        run_id: str,
        stage: str,
        initial_audit: Mapping[str, Any] | None,
        response_contract: str,
        *,
        repair_reason: str,
    ) -> tuple[str | None, str]:
        """Persist the failed first call and one repair reservation before calling."""

        if initial_audit is None:
            return None, "INITIAL_ATTEMPT_AUDIT_UNAVAILABLE"
        repair_attempt_id = uuid4().hex
        with PersistenceUnitOfWork(self.database_path) as unit:
            repo = unit.combat_skillkit_generation_runs
            current = _get_generation_run(unit, run_id)
            if (
                current.pipeline_version < _AUTO_REPAIR_PIPELINE_VERSION
                or current.status != "RUNNING"
                or current.current_stage != stage
            ):
                return None, "RUN_NOT_ELIGIBLE"
            audits = copy.deepcopy(current.audits)
            if any(
                isinstance(item, Mapping)
                and item.get("stage") == stage
                and item.get("attempt_kind") == "AI_REPAIR"
                for item in audits
            ):
                return None, "REPAIR_ALREADY_RESERVED"
            stage_count_before = _provider_attempt_count(audits, stage=stage)
            initial_entry = _tag_provider_attempt(
                initial_audit,
                attempt_id=uuid4().hex,
                attempt_kind="INITIAL_GENERATION",
                attempt_index=stage_count_before + 1,
            )
            audits.append(initial_entry)
            if current.cancel_requested:
                repo.update(
                    run_id,
                    expected_revision=current.revision,
                    audits=audits,
                )
                return None, "CANCELLED_BEFORE_REPAIR"
            if (
                stage_count_before + 1 >= _MAX_PROVIDER_CALLS_PER_STAGE
                or _provider_attempt_count(audits) >= _MAX_PROVIDER_CALLS_PER_RUN
            ):
                repo.update(
                    run_id,
                    expected_revision=current.revision,
                    audits=audits,
                )
                return None, "CALL_BUDGET_EXHAUSTED"
            reservation = {
                "stage": stage,
                "outcome": "IN_PROGRESS",
                "attempt_id": repair_attempt_id,
                "attempt_kind": "AI_REPAIR",
                "attempt_index": stage_count_before + 2,
                "attempt_state": "STARTING",
                "automatic_repair_status": "IN_PROGRESS",
                "repair_reason": repair_reason,
                "provider": current.provider,
                "model": current.model,
                "response_contract": response_contract,
                "provider_call_status": "UNKNOWN",
                "usage": None,
                "output_token_budget": COMPACT_OUTPUT_TOKEN_BUDGETS[stage],
            }
            audits.append(reservation)
            stage_status = dict(current.stage_status)
            stage_status[stage] = "AI_REPAIRING"
            repo.update(
                run_id,
                expected_revision=current.revision,
                expected_cancel_requested=False,
                status="RUNNING",
                stage_status=stage_status,
                audits=audits,
                error=None,
            )
        return repair_attempt_id, "RESERVED"

    def _complete_auto_repair_attempt(
        self,
        run_id: str,
        attempt_id: str,
        completed_audit: Mapping[str, Any],
    ) -> None:
        for _attempt in range(3):
            run = self._load_generation_run(run_id)
            audits = copy.deepcopy(run.audits)
            index = next(
                (
                    index
                    for index, entry in enumerate(audits)
                    if isinstance(entry, Mapping) and entry.get("attempt_id") == attempt_id
                ),
                None,
            )
            if index is None:
                raise PersistenceWriteConflictError(
                    "Auto-repair audit reservation disappeared before completion"
                )
            audits[index] = dict(completed_audit)
            try:
                self._update_generation_run(run_id, audits=audits)
                return
            except PersistenceWriteConflictError:
                continue
        raise PersistenceWriteConflictError(
            "Auto-repair audit could not be committed after concurrent updates"
        )

    def _set_stage_status(self, run_id: str, stage: str, status: str) -> None:
        run = self._load_generation_run(run_id)
        stage_status = dict(run.stage_status)
        stage_status[stage] = status
        self._update_generation_run(
            run_id,
            status="RUNNING",
            current_stage=stage,
            stage_status=stage_status,
        )

    def _stage_internal_failure(
        self,
        stage: str,
        response_contract: str,
        error: Exception,
        audit: Mapping[str, Any],
        artifact: Mapping[str, Any],
    ) -> _StagedGenerationFailure:
        failed_audit = {
            **dict(audit),
            "outcome": "FAILED",
            "validation_result": "NOT_RUN",
            "final_status": "FAILED",
        }
        details = {
            "failure_category": "internal_validation",
            "failure_stage": stage,
            "response_contract": response_contract,
            "exception_type": type(error).__name__,
            "reason_code": "STAGE_VALIDATOR_INTERNAL_ERROR",
            "provider_call_status": audit.get("provider_call_status", "UNKNOWN"),
            **dict(artifact),
        }
        return _StagedGenerationFailure(
            code="COMBAT_SKILLKIT_STAGE_INTERNAL_ERROR",
            message="阶段校验器发生内部错误；没有调用 AI 自动纠错，已保存的阶段仍保留。",
            stage=stage,
            reason_code="STAGE_VALIDATOR_INTERNAL_ERROR",
            details=details,
            audit=failed_audit,
        )

    def _generate_concept_stage(
        self, run: Any, model: Any
    ) -> CombatSkillKitConceptIRV2 | None:
        stage = "core_concept"
        self._set_stage_running(run.run_id, stage)
        if self._load_generation_run(run.run_id).cancel_requested:
            self._finish_generation_cancelled(run.run_id, provider_call_status="NOT_CALLED")
            return None
        prompt = self._build_stage_a_prompt(run)
        def validate_turn(turn: Any) -> tuple[CombatSkillKitConceptIRV2, dict[str, Any]]:
            audit = _stage_invocation_audit(
                stage,
                turn.invocation,
                provider=run.provider,
                model=run.model,
                response_contract=COMBAT_SKILLKIT_CONCEPT_IR_V2,
                output_token_budget=COMPACT_OUTPUT_TOKEN_BUDGETS[stage],
                outcome="SUCCEEDED",
            )
            audit["creative_context_trace"] = _creative_context_trace(prompt.authoring_payload)
            self._set_stage_status(run.run_id, stage, "VALIDATING")
            try:
                concept = CombatSkillKitConceptIRV2.model_validate(turn.structured_output)
            except ValidationError as error:
                artifact = self._save_stage_response_artifact(
                    run, stage, COMBAT_SKILLKIT_CONCEPT_IR_V2,
                    structured_output=turn.structured_output,
                    raw_response=turn.text,
                    audit=audit,
                )
                raise self._stage_validation_failure(
                    stage,
                    "COMBAT_SKILLKIT_CONCEPT_IR_INVALID",
                    "核心玩法概念未通过严格校验；没有进入技能展开阶段。",
                    error,
                    audit,
                    response_contract=COMBAT_SKILLKIT_CONCEPT_IR_V2,
                    response_payload=turn.structured_output,
                    diagnostic_artifact=artifact,
                ) from None
            except Exception as error:
                artifact = self._save_stage_response_artifact(
                    run, stage, COMBAT_SKILLKIT_CONCEPT_IR_V2,
                    structured_output=turn.structured_output,
                    raw_response=turn.text,
                    audit=audit,
                )
                raise self._stage_internal_failure(
                    stage,
                    COMBAT_SKILLKIT_CONCEPT_IR_V2,
                    error,
                    audit,
                    artifact,
                ) from None
            audit["validation_result"] = "PASS"
            audit["final_status"] = "ACCEPTED"
            return concept, audit

        concept, audit = self._generate_stage_with_auto_repair(
            run, model, stage, prompt, validate_turn
        )
        self._persist_stage_success(run.run_id, stage, concept.model_dump(mode="json"), audit)
        return concept

    def _generate_skill_stage(
        self,
        run: Any,
        model: Any,
        concept: CombatSkillKitConceptIRV2,
    ) -> CombatSkillKitMechanicIRV2 | None:
        stage = "skill_mechanics"
        self._set_stage_running(run.run_id, stage)
        if self._load_generation_run(run.run_id).cancel_requested:
            self._finish_generation_cancelled(run.run_id, provider_call_status="NOT_CALLED")
            return None
        prompt = self._build_stage_b_prompt(run, concept)
        def validate_turn(turn: Any) -> tuple[CombatSkillKitAuthoringIRV1 | CombatSkillKitMechanicIRV2 | CombatSkillKitMechanicIntentIRV1, dict[str, Any]]:
            version = turn.structured_output.get("schema_version") if isinstance(turn.structured_output, Mapping) else None
            source_response_contract = (
                COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1 if version == COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1 else
                COMBAT_SKILLKIT_SKILL_IR_V2 if version == COMBAT_SKILLKIT_SKILL_IR_V2 else
                COMBAT_SKILLKIT_AUTHORING_IR_V1
            )
            audit = _stage_invocation_audit(
                stage,
                turn.invocation,
                provider=run.provider,
                model=run.model,
                response_contract=source_response_contract,
                output_token_budget=COMPACT_OUTPUT_TOKEN_BUDGETS[stage],
                outcome="SUCCEEDED",
            )
            audit["creative_context_trace"] = _creative_context_trace(prompt.authoring_payload)
            normalized_payload = turn.structured_output
            normalization_operations: list[dict[str, str]] = []
            try:
                self._set_stage_status(run.run_id, stage, "DETERMINISTIC_REPAIR")
                # Slot-alias normalization is lossless and applies to both the
                # semantic intent contract and older saved response formats.
                if isinstance(turn.structured_output, Mapping):
                    normalized_payload, normalization_operations = normalize_stage_b_response_v2(
                        turn.structured_output, concept
                    )
                audit["normalization_operations"] = normalization_operations
                if isinstance(normalized_payload, Mapping):
                    self._capture_authoring_draft(run, normalized_payload)
                self._set_stage_status(run.run_id, stage, "VALIDATING")
                if normalized_payload.get("schema_version") == COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1:
                    validate_stage_b_skill_slots(normalized_payload)
                    authoring = CombatSkillKitMechanicIntentIRV1.model_validate(normalized_payload)
                    mechanics = compile_skillkit_mechanic_intent(authoring, concept)
                elif normalized_payload.get("schema_version") == COMBAT_SKILLKIT_SKILL_IR_V2:
                    validate_stage_b_skill_slots(normalized_payload)
                    authoring = CombatSkillKitMechanicIRV2.model_validate(normalized_payload)
                    mechanics = authoring
                else:
                    if normalized_payload.get("schema_version") == COMBAT_SKILLKIT_AUTHORING_IR_V1:
                        validate_stage_b_skill_slots(normalized_payload)
                    authoring = CombatSkillKitAuthoringIRV1.model_validate(normalized_payload)
                    mechanics = authoring_to_mechanics(authoring)
                validate_mechanics_against_concept(concept, mechanics)
            except CreativeIRValidationError as error:
                artifact = self._save_stage_response_artifact(
                    run, stage, source_response_contract,
                    structured_output=turn.structured_output,
                    raw_response=turn.text,
                    audit=audit,
                )
                raise self._stage_validation_failure(
                    stage,
                    "COMBAT_SKILLKIT_SKILL_IR_INVALID",
                    "技能机制引用无效；已保存的核心玩法阶段仍可恢复。",
                    error,
                    audit,
                    response_contract=source_response_contract,
                    field_paths=list(error.field_paths),
                    response_payload=(normalized_payload if isinstance(normalized_payload, Mapping) else None),
                    diagnostic_artifact=artifact,
                    normalization_operations=normalization_operations,
                ) from None
            except ValidationError as error:
                artifact = self._save_stage_response_artifact(
                    run, stage, source_response_contract,
                    structured_output=turn.structured_output,
                    raw_response=turn.text,
                    audit=audit,
                )
                raise self._stage_validation_failure(
                    stage,
                    "COMBAT_SKILLKIT_SKILL_IR_INVALID",
                    "技能机制展开未通过严格校验；核心玩法阶段已保留。",
                    error,
                    audit,
                    response_contract=source_response_contract,
                    response_payload=(normalized_payload if isinstance(normalized_payload, Mapping) else None),
                    diagnostic_artifact=artifact,
                    normalization_operations=normalization_operations,
                ) from None
            except Exception as error:
                artifact = self._save_stage_response_artifact(
                    run, stage, source_response_contract,
                    structured_output=turn.structured_output,
                    raw_response=turn.text,
                    audit=audit,
                )
                raise self._stage_internal_failure(
                    stage,
                    source_response_contract,
                    error,
                    audit,
                    artifact,
                ) from None
            audit["validation_result"] = "PASS"
            audit["final_status"] = "ACCEPTED"
            if isinstance(authoring, CombatSkillKitMechanicIntentIRV1):
                audit["source_mechanic_intent_ir"] = authoring.model_dump(mode="json")
            return authoring, audit

        authoring, audit = self._generate_stage_with_auto_repair(
            run, model, stage, prompt, validate_turn
        )
        if isinstance(authoring, CombatSkillKitAuthoringIRV1):
            mechanics = authoring_to_mechanics(authoring)
        elif isinstance(authoring, CombatSkillKitMechanicIntentIRV1):
            mechanics = compile_skillkit_mechanic_intent(authoring, concept)
        else:
            mechanics = authoring
        compiled_payload = mechanics.model_dump(mode="json")
        self._merge_missing_authoring_skills(run, compiled_payload)
        self._persist_stage_success(run.run_id, stage, compiled_payload, audit)
        return mechanics

    def _generate_numeric_constellation_stage(
        self,
        run: Any,
        model: Any,
        concept: CombatSkillKitConceptIRV1 | CombatSkillKitConceptIRV2,
        mechanics: CombatSkillKitMechanicIRV1 | CombatSkillKitMechanicIRV2,
    ) -> CombatSkillKitNumericIRV2 | None:
        stage = "numeric_constellations"
        self._set_stage_running(run.run_id, stage)
        if self._load_generation_run(run.run_id).cancel_requested:
            self._finish_generation_cancelled(run.run_id, provider_call_status="NOT_CALLED")
            return None
        try:
            prompt = self._build_stage_c_prompt(run, concept, mechanics)
        except CreativeIRValidationError as error:
            raise _StagedGenerationFailure(
                code="COMBAT_SKILLKIT_NUMERIC_TARGETS_INVALID",
                message="无法为已保存的技能结构建立数值目标；A、B 阶段内容已保留。",
                stage=stage,
                reason_code=error.reason_code,
                details={
                    "field_paths": list(error.field_paths),
                    "provider_call_status": "NOT_CALLED",
                    "response_contract": COMBAT_SKILLKIT_NUMERIC_IR_V2,
                },
            ) from None
        targets = build_numeric_targets(concept, mechanics)

        def validate_turn(turn: Any) -> tuple[CombatSkillKitNumericIRV2, dict[str, Any]]:
            audit = _stage_invocation_audit(
                stage,
                turn.invocation,
                provider=run.provider,
                model=run.model,
                response_contract=COMBAT_SKILLKIT_NUMERIC_IR_V2,
                output_token_budget=COMPACT_OUTPUT_TOKEN_BUDGETS[stage],
                outcome="SUCCEEDED",
            )
            audit["creative_context_trace"] = _creative_context_trace(prompt.authoring_payload)
            normalized_payload = turn.structured_output
            normalization_operations: list[str] = []
            try:
                self._set_stage_status(run.run_id, stage, "DETERMINISTIC_REPAIR")
                normalized_payload, normalization_operations = normalize_numeric_ir_response(
                    turn.structured_output,
                    targets,
                )
                audit["normalization_operations"] = normalization_operations
                self._set_stage_status(run.run_id, stage, "VALIDATING")
                numeric = CombatSkillKitNumericIRV2.model_validate(normalized_payload)
                standard_curve = run.base_kit.get("_numeric_growth_curve_snapshot")
                validate_numeric_ir_v2(
                    numeric,
                    targets,
                    standard_growth_curve=(
                        standard_curve if isinstance(standard_curve, dict) else None
                    ),
                )
            except CreativeIRValidationError as error:
                artifact = self._save_stage_response_artifact(
                    run, stage, COMBAT_SKILLKIT_NUMERIC_IR_V2,
                    structured_output=turn.structured_output,
                    raw_response=turn.text,
                    audit=audit,
                )
                message = {
                    "NUMERIC_GROWTH_CURVE_REQUIRED": "缺少标准曲线，且部分伤害目标没有明确的自定义成长曲线。",
                    "NUMERIC_GROWTH_TARGET_INVALID": "自定义成长曲线引用了无效、重复或不适用的数值目标。",
                    "NUMERIC_IR_TARGET_INVALID": "数值提案缺少必需目标或包含未声明目标。",
                }.get(error.reason_code, "数值提案未通过严格的目标与曲线校验。")
                raise self._stage_validation_failure(
                    stage,
                    "COMBAT_SKILLKIT_NUMERIC_IR_INVALID",
                    message + "A、B 阶段成果仍然保留。",
                    error,
                    audit,
                    response_contract=COMBAT_SKILLKIT_NUMERIC_IR_V2,
                    field_paths=list(error.field_paths),
                    response_payload=(
                        normalized_payload if isinstance(normalized_payload, Mapping) else None
                    ),
                    diagnostic_artifact=artifact,
                    normalization_operations=[
                        {"operation": item} for item in normalization_operations
                    ],
                ) from None
            except ValidationError as error:
                artifact = self._save_stage_response_artifact(
                    run, stage, COMBAT_SKILLKIT_NUMERIC_IR_V2,
                    structured_output=turn.structured_output,
                    raw_response=turn.text,
                    audit=audit,
                )
                raise self._stage_validation_failure(
                    stage,
                    "COMBAT_SKILLKIT_NUMERIC_IR_INVALID",
                    "数值与命座提案未通过严格校验；A、B 阶段成果仍然保留。",
                    error,
                    audit,
                    response_contract=COMBAT_SKILLKIT_NUMERIC_IR_V2,
                    response_payload=(
                        normalized_payload if isinstance(normalized_payload, Mapping) else None
                    ),
                    diagnostic_artifact=artifact,
                    normalization_operations=[
                        {"operation": item} for item in normalization_operations
                    ],
                ) from None
            except Exception as error:
                artifact = self._save_stage_response_artifact(
                    run, stage, COMBAT_SKILLKIT_NUMERIC_IR_V2,
                    structured_output=turn.structured_output,
                    raw_response=turn.text,
                    audit=audit,
                )
                raise self._stage_internal_failure(
                    stage,
                    COMBAT_SKILLKIT_NUMERIC_IR_V2,
                    error,
                    audit,
                    artifact,
                ) from None
            audit["validation_result"] = "PASS"
            audit["final_status"] = "ACCEPTED"
            return numeric, audit

        numeric, audit = self._generate_stage_with_auto_repair(
            run, model, stage, prompt, validate_turn
        )
        self._persist_stage_success(run.run_id, stage, numeric.model_dump(mode="json"), audit)
        return numeric

    def _compile_generation_run(
        self,
        run_id: str,
        concept: CombatSkillKitConceptIRV1 | CombatSkillKitConceptIRV2,
        mechanics: CombatSkillKitMechanicIRV1 | CombatSkillKitMechanicIRV2,
        numeric: CombatSkillKitNumericIRV1 | CombatSkillKitNumericIRV2,
    ) -> None:
        run = self._load_generation_run(run_id)
        self._set_stage_running(run_id, "compile")
        try:
            kit = compile_creative_ir_to_skillkit_v2(
                concept,
                mechanics,
                numeric,
                base_kit=run.base_kit,
            )
            if isinstance(run.skill_proposal, Mapping):
                if run.skill_proposal.get("schema_version") == COMBAT_SKILLKIT_AUTHORING_IR_V1:
                    mechanism_notes = CombatSkillKitAuthoringIRV1.model_validate(run.skill_proposal).mechanism_notes
                elif run.skill_proposal.get("schema_version") == COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1:
                    mechanism_notes = CombatSkillKitMechanicIntentIRV1.model_validate(run.skill_proposal).mechanism_notes
                else:
                    mechanism_notes = []
                if mechanism_notes:
                    # These notes remain proposals. They cannot serve as executed
                    # rules, feature bindings, or evidence of mechanism coverage.
                    kit.team_synergy["authoring_mechanism_notes"] = list(mechanism_notes)
                    kit.validation_metadata["authoring_mechanism_status"] = "MECHANISM_UNVERIFIED"
        except CreativeIRValidationError as error:
            raise _StagedGenerationFailure(
                code="COMBAT_SKILLKIT_COMPILE_FAILED",
                message="确定性编译未通过；A、B、C 阶段结果已保留，可恢复编译。",
                stage="compile",
                reason_code=error.reason_code,
                details={"field_paths": list(error.field_paths)},
            ) from None
        except Exception as error:
            raise _StagedGenerationFailure(
                code="COMBAT_SKILLKIT_COMPILE_FAILED",
                message="SkillKit 组装失败；A、B、C 阶段结果已保留。",
                stage="compile",
                reason_code="COMPILED_SKILLKIT_SCHEMA_INVALID",
                details={"exception_type": type(error).__name__},
            ) from None

        missing_fields = _missing_ai_generation_fields(kit, ["all"])
        self._attach_compiled_authoring_curves(run_id, kit.model_dump(mode="json"))
        if missing_fields:
            run = self._load_generation_run(run_id)
            self._update_generation_run(
                run_id,
                final_kit=kit.model_dump(mode="json"),
                stage_status={**run.stage_status, "compile": "FAILED"},
            )
            raise _StagedGenerationFailure(
                code="COMBAT_SKILLKIT_AI_RESPONSE_INCOMPLETE",
                message="编译结果缺少完整技能组必需内容；提案保留为待审核草稿。",
                stage="compile",
                reason_code="COMPILED_SKILLKIT_INCOMPLETE",
                details={"missing_fields": missing_fields},
            )

        run = self._load_generation_run(run_id)
        stage_status = dict(run.stage_status)
        stage_status["compile"] = "SUCCEEDED"
        self._update_generation_run(
            run_id,
            stage_status=stage_status,
        )
        self._set_stage_running(run_id, "mechanism_validation")
        evaluation = self.evaluate(kit.model_dump(mode="json"))
        blocking_findings = [
            item for item in evaluation.get("findings", [])
            if isinstance(item, Mapping) and item.get("blocking") is True and not item.get("approval_only")
        ]
        canon_status = evaluation.get("canon", {}).get("status")
        final_kit = evaluation.get("kit", kit.model_dump(mode="json"))
        if blocking_findings or canon_status == "FAILED":
            self._update_generation_run(
                run_id,
                final_kit=final_kit,
            )
            raise _StagedGenerationFailure(
                code="COMBAT_SKILLKIT_MECHANISM_VALIDATION_FAILED",
                message="完整技能组没有通过机制或 Canon 校验；内容已保留供检查，未标记为成功。",
                stage="mechanism_validation",
                reason_code="COMBAT_SKILLKIT_BLOCKING_FINDINGS",
                details={
                    "field_paths": [
                        item.get("field_path", "$root")
                        for item in blocking_findings
                    ],
                    "finding_codes": [item.get("code", "UNKNOWN") for item in blocking_findings],
                    "canon_status": canon_status,
                },
            )
        run = self._load_generation_run(run_id)
        stage_status = dict(run.stage_status)
        stage_status["mechanism_validation"] = evaluation.get("mechanism_verification", {}).get("status", "NOT_RUN")
        stage_status["human_review"] = "REVIEW_REQUIRED"
        with PersistenceUnitOfWork(self.database_path) as unit:
            current = _get_generation_run(unit, run_id)
            unit.combat_skillkit_generation_runs.update(
                run_id,
                expected_revision=current.revision,
                expected_cancel_requested=False,
                status="SUCCEEDED",
                current_stage="human_review",
                stage_status=stage_status,
                final_kit=final_kit,
                error=None,
            )

    def _invoke_stage(
        self,
        model: Any,
        prompt: AgentPrompt,
        stage: str,
        provider: str,
        model_id: str,
        *,
        run: Any,
    ) -> Any:
        try:
            with default_invocation_context(budget_seconds=90.0):
                turn = model.generate(prompt)
        except (ModelError, ModelConfigurationError) as error:
            audits = model_invocations_from_error(error)
            audit = _stage_invocation_audit(
                stage,
                audits[-1] if audits else None,
                provider=provider,
                model=model_id,
                response_contract=prompt.response_format,
                output_token_budget=COMPACT_OUTPUT_TOKEN_BUDGETS[stage],
                outcome="FAILED",
            )
            details = _ai_generation_failure_details(
                error,
                response_contract=prompt.response_format,
                model_invocations=audits,
            )
            details.update({
                "failure_stage": stage,
                "output_token_budget": COMPACT_OUTPUT_TOKEN_BUDGETS[stage],
            })
            audit["repair_reason"] = details.get("reason_code")
            if details.get("failure_category") in {
                "response_contract", "response_truncated"
            }:
                audit["validation_result"] = "FAIL"
                audit["final_status"] = "REJECTED"
            artifact = self._save_stage_response_artifact(
                run,
                stage,
                prompt.response_format,
                raw_response=getattr(error, "private_raw_response", None),
                truncated=details.get("reason_code") == "OUTPUT_TRUNCATED",
                audit=audit,
            )
            details.update(artifact)
            truncated = details.get("reason_code") == "OUTPUT_TRUNCATED"
            raise _StagedGenerationFailure(
                code=(
                    "COMBAT_SKILLKIT_AI_OUTPUT_TRUNCATED"
                    if truncated
                    else "COMBAT_SKILLKIT_AI_FAILED"
                    if not isinstance(error, ModelMalformedResponseError)
                    else "COMBAT_SKILLKIT_AI_RESPONSE_INVALID"
                ),
                message=(
                    "本阶段输出被截断；已完成阶段仍保留，没有自动重试。"
                    if truncated
                    else "本阶段模型响应无效；已完成阶段仍保留，没有自动重试。"
                    if isinstance(error, ModelMalformedResponseError)
                    else _model_failure_message(error)
                ),
                stage=stage,
                reason_code=str(details.get("reason_code", "PROVIDER_REQUEST_FAILED")),
                details=details,
                audit=audit,
            ) from None
        if not isinstance(getattr(turn, "structured_output", None), Mapping):
            invocation = getattr(turn, "invocation", None)
            audit = _stage_invocation_audit(
                stage,
                invocation,
                provider=provider,
                model=model_id,
                response_contract=prompt.response_format,
                output_token_budget=COMPACT_OUTPUT_TOKEN_BUDGETS[stage],
                outcome="FAILED",
            )
            audit["repair_reason"] = "STRUCTURED_OUTPUT_MISSING"
            audit["validation_result"] = "FAIL"
            audit["final_status"] = "REJECTED"
            artifact = self._save_stage_response_artifact(
                run,
                stage,
                prompt.response_format,
                raw_response=getattr(turn, "text", None),
                truncated=getattr(turn, "finish_reason", None) == "length",
                audit=audit,
            )
            raise _StagedGenerationFailure(
                code="COMBAT_SKILLKIT_STAGE_RESPONSE_INVALID",
                message="模型没有返回结构化对象；已完成阶段仍保留。",
                stage=stage,
                reason_code="STRUCTURED_OUTPUT_MISSING",
                details={
                    "response_contract": prompt.response_format,
                    "output_token_budget": COMPACT_OUTPUT_TOKEN_BUDGETS[stage],
                    "provider_call_status": audit["provider_call_status"],
                    "field_paths": ["$root"],
                    **artifact,
                },
                audit=audit,
            )
        response_characters = len(json.dumps(
            turn.structured_output,
            ensure_ascii=False,
            separators=(",", ":"),
        ))
        character_budget = COMPACT_OUTPUT_CHARACTER_BUDGETS[stage]
        if response_characters > character_budget:
            invocation = getattr(turn, "invocation", None)
            audit = _stage_invocation_audit(
                stage,
                invocation,
                provider=provider,
                model=model_id,
                response_contract=prompt.response_format,
                output_token_budget=COMPACT_OUTPUT_TOKEN_BUDGETS[stage],
                outcome="FAILED",
            )
            audit["response_character_count"] = response_characters
            audit["repair_reason"] = "COMPACT_IR_CHARACTER_BUDGET_EXCEEDED"
            audit["validation_result"] = "FAIL"
            audit["final_status"] = "REJECTED"
            artifact = self._save_stage_response_artifact(
                run,
                stage,
                prompt.response_format,
                structured_output=turn.structured_output,
                raw_response=getattr(turn, "text", None),
                truncated=getattr(turn, "finish_reason", None) == "length",
                audit=audit,
            )
            raise _StagedGenerationFailure(
                code="COMBAT_SKILLKIT_STAGE_RESPONSE_TOO_LARGE",
                message="本阶段结构化结果超过紧凑提案上限；已完成阶段保留，没有自动重试。",
                stage=stage,
                reason_code="COMPACT_IR_CHARACTER_BUDGET_EXCEEDED",
                details={
                    "response_contract": prompt.response_format,
                    "response_character_count": response_characters,
                    "maximum_response_characters": character_budget,
                    "output_token_budget": COMPACT_OUTPUT_TOKEN_BUDGETS[stage],
                    "provider_call_status": audit["provider_call_status"],
                    **artifact,
                },
                audit=audit,
            )
        return turn

    def _stage_validation_failure(
        self,
        stage: str,
        code: str,
        message: str,
        error: Exception,
        audit: dict[str, Any],
        *,
        response_contract: str,
        field_paths: list[str] | None = None,
        response_payload: Mapping[str, Any] | None = None,
        diagnostic_artifact: Mapping[str, Any] | None = None,
        normalization_operations: list[dict[str, str]] | None = None,
    ) -> _StagedGenerationFailure:
        if isinstance(error, ValidationError):
            field_errors = _safe_validation_field_errors(error, response_payload)
        elif isinstance(error, CreativeIRValidationError):
            field_errors = _safe_creative_ir_field_errors(error, response_payload)
        else:
            field_errors = []
        for field_error in field_errors:
            field_error.setdefault("expected", field_error.get("expected_type", "符合当前阶段契约"))
            field_error.setdefault("validation_message", field_error.get("message", "结构校验未通过。"))
            field_error.setdefault(
                "repair_guidance",
                _repair_guidance_for(
                    field_error.get("rule_code", "SCHEMA_RULE_NOT_CLASSIFIED"),
                    field_error.get("error_type", "validation_error"),
                ),
            )
        paths = field_paths or [item["field_path"] for item in field_errors]
        details = {
            "failure_category": "schema_validation",
            "failure_stage": stage,
            "response_contract": response_contract,
            "output_token_budget": COMPACT_OUTPUT_TOKEN_BUDGETS[stage],
            "exception_type": type(error).__name__,
            "reason_code": "STAGE_RESPONSE_SCHEMA_INVALID",
            "provider_call_status": audit["provider_call_status"],
            "field_errors": field_errors,
            "field_paths": paths,
        }
        if isinstance(error, CreativeIRValidationError):
            details.update(error.details)
        if normalization_operations:
            details["normalization_operations"] = normalization_operations
        if diagnostic_artifact is not None:
            details.update(diagnostic_artifact)
        failed_audit = {
            **audit,
            "outcome": "FAILED",
            "validation_result": "FAIL",
            "final_status": "REJECTED",
            "repair_reason": (
                error.reason_code
                if isinstance(error, CreativeIRValidationError)
                else "STAGE_RESPONSE_SCHEMA_INVALID"
            ),
            "field_paths": paths,
        }
        return _StagedGenerationFailure(
            code=code,
            message=message,
            stage=stage,
            reason_code="STAGE_RESPONSE_SCHEMA_INVALID",
            details=details,
            audit=failed_audit,
            repair_candidate=response_payload,
        )

    def _save_stage_response_artifact(
        self,
        run: Any,
        stage: str,
        response_contract: str,
        *,
        structured_output: Any = None,
        raw_response: str | None = None,
        truncated: bool = False,
        audit: Mapping[str, Any] | None = None,
    ) -> dict[str, str | bool]:
        if self.response_artifact_store is None:
            return {"diagnostic_artifact_status": "UNAVAILABLE"}
        structured_payload = (
            structured_output if isinstance(structured_output, Mapping) else None
        )
        if structured_payload is None and raw_response is None:
            return {"diagnostic_artifact_status": "NOT_SAVED"}
        audit = audit if isinstance(audit, Mapping) else {}
        try:
            reference = self.response_artifact_store.save(
                run_id=run.run_id,
                stage=stage,
                response_contract=response_contract,
                structured_output=structured_payload,
                raw_response=raw_response,
                truncated=truncated,
                provider=audit.get("provider"),
                model=audit.get("model"),
                request_id=audit.get("provider_request_id"),
                usage=audit.get("usage"),
                finish_reason=audit.get("finish_reason"),
            )
        except StageResponseArtifactError:
            return {"diagnostic_artifact_status": "STORE_FAILED"}
        return {
            "diagnostic_artifact_id": reference.artifact_id,
            "diagnostic_artifact_expires_at": reference.expires_at,
            "diagnostic_artifact_status": "AVAILABLE",
            "diagnostic_artifact_stage": stage,
            "diagnostic_artifact_truncated": truncated,
        }

    def _character_creative_context(
        self,
        run: Any,
        *,
        task_goal: str,
        user_supplement: str = "",
        draft_revision: int | None = None,
        current_source: bool = False,
        include_personality: bool = True,
    ) -> dict[str, Any]:
        """Assemble role-bound facts with explicit provenance for one operation."""

        source_context = run.character_context
        source_fingerprint = run.source_fingerprint
        profile_version = source_context.get(_PROFILE_CONTEXT_METADATA_KEY)
        private_profile_metadata = source_context.get(_PRIVATE_PROFILE_DOCUMENT_KEY)
        source_kind = (
            "USER_PROVIDED_PROFILE"
            if run.base_kit.get("source_world") == "new_character"
            else "PROJECT_CANON"
        )
        private_profile_document: Mapping[str, Any]
        if current_source and source_kind == "PROJECT_CANON":
            try:
                current_character = self.world.get_character(run.character_id)
            except CombatWorldError as error:
                raise _world_error(error) from error
            source_context = current_character.context
            source_fingerprint = current_character.source_fingerprint
            profile_version = _character_profile_version(run.character_id, source_context)
            private_profile_document = self._read_private_profile_document(run.character_id)
        elif isinstance(private_profile_metadata, Mapping):
            expected_document_version = private_profile_metadata.get("source_version")
            if private_profile_metadata.get("status") == "MATCHED" and isinstance(
                expected_document_version, str
            ):
                private_profile_document = self._read_private_profile_document(
                    run.character_id,
                    expected_source_version=expected_document_version,
                )
            else:
                private_profile_document = private_profile_metadata
        else:
            # Historical runs created before the source link stay reproducible;
            # they do not silently gain a newly discovered private document.
            private_profile_document = LocalCharacterProfileGuide.unavailable_result(
                "NOT_SNAPSHOTTED"
            )

        if not isinstance(profile_version, str):
            profile_version = _character_profile_version(run.character_id, source_context)

        source_budget_metadata = source_context.get(_CONTEXT_BUDGET_METADATA_KEY, {})
        source_budget_metadata = (
            source_budget_metadata if isinstance(source_budget_metadata, Mapping) else {}
        )
        profile_source = {
            key: value for key, value in source_context.items()
            if key not in {
                _CONTEXT_BUDGET_METADATA_KEY,
                _PROFILE_CONTEXT_METADATA_KEY,
                _PRIVATE_PROFILE_DOCUMENT_KEY,
            }
        }
        facts, budget_omitted_sections, truncated_sections = _compact_character_context_with_diagnostics(
            profile_source
        )
        budget_omitted_sections = sorted(set(budget_omitted_sections).union(
            item for item in source_budget_metadata.get("omitted_sections", [])
            if isinstance(item, str)
        ))
        truncated_sections = sorted(set(truncated_sections).union(
            item for item in source_budget_metadata.get("truncated_sections", [])
            if isinstance(item, str)
        ))
        personality_sections = {
            "personality", "life", "social_identity", "motivation", "history", "narrative",
            "relationships", "interests", "speech_style", "communication_style",
            "emotional_expression", "aesthetic", "agent_profile", "character_hook",
        }
        omitted_reasons = {section: "context_budget" for section in budget_omitted_sections}
        omitted_sections = list(budget_omitted_sections)
        if not include_personality:
            numeric_omissions = personality_sections.intersection(
                set(facts) | set(budget_omitted_sections)
            )
            omitted_sections.extend(numeric_omissions)
            omitted_reasons.update({section: "not_relevant_to_numeric_design" for section in numeric_omissions})
            facts = {key: value for key, value in facts.items() if key not in personality_sections}
            truncated_sections = [
                section for section in truncated_sections if section not in personality_sections
            ]
            private_profile_document = {
                **LocalCharacterProfileGuide.metadata_only(dict(private_profile_document)),
                "included_for_operation": False,
                "omitted_reason": "not_relevant_to_numeric_design",
            }
        else:
            private_profile_document = {
                **LocalCharacterProfileGuide.metadata_only(dict(private_profile_document)),
                "included_for_operation": bool(private_profile_document.get("available")),
                "content": private_profile_document.get("excerpt"),
            }

        domain_sections = {
            "人物内核": ("personality", "motivation", "history", "narrative", "life"),
            "行为与表达": ("agent_profile", "speech_style", "communication_style", "emotional_expression"),
            "人物关系与生活": ("relationships", "social_identity", "life"),
            "战斗定位": ("ability", "gameplay", "combat_context"),
            "正式边界": ("canon_constraints", "official_contact"),
        }
        missing_domains = [
            label
            for label, sections in domain_sections.items()
            if not any(_has_context_value(facts.get(section)) for section in sections)
        ]
        return {
            "character": {
                "character_id": run.character_id,
                "display_name": run.base_kit.get("display_name", run.character_id),
                "source_fingerprint": source_fingerprint,
                "profile_version": profile_version,
            },
            "sources": {
                "character_profile": {
                    "kind": source_kind,
                    "authority": "PROJECT_CANON" if source_kind == "PROJECT_CANON" else "USER_PROVIDED_FOR_CURRENT_DESIGN",
                    "version": profile_version,
                    "registry_version": source_fingerprint,
                    "facts": facts,
                    "included_sections": sorted(facts),
                    "omitted_sections": sorted(set(omitted_sections)),
                    "omission_reasons": omitted_reasons,
                    "truncated_sections": truncated_sections,
                    "missing_domains": missing_domains,
                },
                "private_profile_document": private_profile_document,
                "user_requirement": {
                    "kind": "USER_REQUIREMENT",
                    "scope": "current_operation",
                    "content": run.brief,
                },
                "user_supplement": {
                    "kind": "USER_SUPPLEMENT",
                    "scope": "current_operation",
                    "content": user_supplement,
                },
                "current_draft": {
                    "kind": "CURRENT_DRAFT",
                    "revision": draft_revision,
                    "content_is_passed_separately": True,
                },
            },
            "task_goal": task_goal,
            "creative_guidance": (
                [
                    "结合角色的个性、日常习惯、兴趣、关系和表达方式设计可辨识的行动与文案。",
                    "不要只按属性或职业套命名/表现模板；人物资料是创作依据，不是关键词拼接表。",
                    "生成技能与命座整组名称前，先从可用的人物性格、行为习惯、关系、兴趣、经历、表达方式和战斗表现中辨认多个真实侧面；每个名字只选与当前技能功能或命座变化相关的侧面，不要求覆盖全部维度。",
                    "同组名称要保留角色整体气质，同时让各技能与命座有不同的表达切口；不要让单一属性、单项兴趣、单个词根或固定句式支配整组。",
                    "重复意象仅在它确实表达有意的系列关系时使用；名称质量通过创作关联说明改善，不设置硬性字词禁令或风格配额。",
                    "agent_profile 只用于语言表达与沟通方式；不得据此推断角色的实际知识、Lore 访问资格或已确认信念，知识边界仍由现有 Canon 与 KnowledgeResolver 决定。",
                    "私有指南只作人物创作参考，不是 Canon；不得把其中未确认内容改写成正式能力或世界规则。",
                ]
                if include_personality
                else [
                    "本任务只依据当前技能机制、允许的参数目标、数值约束和草稿修订设计数值。",
                    "人物性格、生活、关系、表达方式和私有指南内容不进入本次数值请求。",
                ]
            ),
            "authority_boundaries": {
                "reference_corpus": "NOT_USED_AS_CANON",
                "private_profile_document": "REFERENCE_ONLY_NOT_CANON",
                "ai_suggestions": "PROPOSAL_ONLY_UNTIL_USER_APPLIES",
            },
        }

    def _build_stage_a_prompt(self, run: Any) -> AgentPrompt:
        base = run.base_kit
        view = _combat_designer_character_view(run.character_id, base["display_name"])
        creative_context = self._character_creative_context(
            run,
            task_goal="根据角色人设和当前需求建立战斗核心概念；不要把草稿提案写回正式角色设定。",
        )
        return AgentPrompt(
            system_contract=_CORE_STAGE_SYSTEM_CONTRACT,
            character=view,
            runtime=_combat_designer_runtime_view(),
            messages=(ConversationMessage("user", "完成阶段 A：只提交紧凑的核心玩法概念 IR。"),),
            available_tools=(),
            session_id=f"combat-designer-{run.run_id}-concept",
            turn_number=1,
            response_format=COMBAT_SKILLKIT_CONCEPT_IR_V2,
            invocation_purpose="combat_skillkit_core_concept",
            max_output_tokens=COMPACT_OUTPUT_TOKEN_BUDGETS["core_concept"],
            authoring_payload={
                "brief": run.brief,
                "character_id": run.character_id,
                "display_name": base["display_name"],
                "source_fingerprint": run.source_fingerprint,
                "confirmed_combat_identity": _confirmed_identity(base),
                "identity_value_map": {
                    "axis_support": "support",
                },
                "existing_combat_profile": _compact_kit_for_stage_a(base),
                "character_creative_context": creative_context,
            },
        )

    def _build_stage_b_prompt(
        self,
        run: Any,
        concept: CombatSkillKitConceptIRV1 | CombatSkillKitConceptIRV2,
    ) -> AgentPrompt:
        creative_context = self._character_creative_context(
            run,
            task_goal="在相同角色人设依据下展开技能机制、动作表现和技能描述；不得超出已确认的核心概念。",
        )
        return AgentPrompt(
            system_contract=_AUTHORING_STAGE_SYSTEM_CONTRACT,
            character=_combat_designer_character_view(run.character_id, run.base_kit["display_name"]),
            runtime=_combat_designer_runtime_view(),
            messages=(ConversationMessage("user", "只根据已确认的核心玩法展开技能机制，不要添加数值。"),),
            available_tools=(),
            session_id=f"combat-designer-{run.run_id}-skills",
            turn_number=2,
            response_format=COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
            invocation_purpose="combat_skillkit_skill_mechanics",
            max_output_tokens=COMPACT_OUTPUT_TOKEN_BUDGETS["skill_mechanics"],
            authoring_payload={
                "character_creative_context": creative_context,
                "core_concept": _concept_digest(concept),
                "mechanic_contract": stage_b_mechanic_intent_contract(concept),
                "conditioned_damage_runtime_contract": conditioned_damage_runtime_contract(),
            },
        )

    def _build_stage_c_prompt(
        self,
        run: Any,
        concept: CombatSkillKitConceptIRV1 | CombatSkillKitConceptIRV2,
        mechanics: CombatSkillKitMechanicIRV1 | CombatSkillKitMechanicIRV2,
    ) -> AgentPrompt:
        targets = build_numeric_targets(concept, mechanics)
        creative_context = self._character_creative_context(
            run,
            task_goal=(
                "使用同一角色人设为 C1–C6 设计主题与效果；数值只能由机制和数值目标决定，人物设定不得改变倍率、成长公式或参数 ID。"
            ),
        )
        standard_curve = run.base_kit.get("_numeric_growth_curve_snapshot")
        standard_curve_id = (
            standard_curve.get("curve_id")
            if isinstance(standard_curve, Mapping)
            and isinstance(standard_curve.get("curve_id"), str)
            else None
        )
        target_values = [
            item.as_prompt_value(default_growth_curve_id=standard_curve_id)
            for item in targets
        ]
        growth_target_ids = [item.key for item in targets if item.growth_scaled]
        return AgentPrompt(
            system_contract=_NUMERIC_STAGE_SYSTEM_CONTRACT,
            character=_combat_designer_character_view(run.character_id, run.base_kit["display_name"]),
            runtime=_combat_designer_runtime_view(),
            messages=(ConversationMessage("user", "完成阶段 C：只填允许的数值目标并创作六命座。"),),
            available_tools=(),
            session_id=f"combat-designer-{run.run_id}-numbers",
            turn_number=3,
            response_format=COMBAT_SKILLKIT_NUMERIC_IR_V2,
            invocation_purpose="combat_skillkit_numeric_constellations",
            max_output_tokens=COMPACT_OUTPUT_TOKEN_BUDGETS["numeric_constellations"],
            authoring_payload={
                "brief": run.brief,
                "character_creative_context": creative_context,
                "concept_digest": _concept_digest(concept),
                "skill_digest": _skill_mechanics_digest(mechanics),
                "numeric_targets": target_values,
                "standard_growth_curve": standard_curve_id,
                "growth_target_ids": growth_target_ids,
                "q_mode_names": [
                    mode.name for mode in mechanics.skills["q"].modes
                ],
                "allowed_c6_followup_target_ids": [
                    item.key for item in targets
                    if item.growth_scaled and item.key.startswith("damage_q_")
                ],
                "custom_curve_anchor_levels": [6, 12, 15],
                "growth_curve_rule": (
                    "未列入 growth_curve_overrides 的目标使用 standard_growth_curve；"
                    "若无标准曲线，优先用一条自定义曲线覆盖全部 CUSTOM_CURVE_REQUIRED 目标；"
                    "CUSTOM_CURVE_REQUIRED 是提示标记，不能作为 curve_id。"
                ),
            },
        )

    def _set_stage_running(self, run_id: str, stage: str) -> None:
        run = self._load_generation_run(run_id)
        stage_status = dict(run.stage_status)
        stage_status[stage] = "RUNNING"
        self._update_generation_run(
            run_id,
            status="RUNNING",
            current_stage=stage,
            stage_status=stage_status,
            error=None,
        )

    def _persist_stage_success(
        self,
        run_id: str,
        stage: str,
        proposal: dict[str, Any],
        audit: dict[str, Any],
    ) -> None:
        run = self._load_generation_run(run_id)
        stage_status = dict(run.stage_status)
        stage_status[stage] = "SUCCEEDED"
        audits = copy.deepcopy(run.audits)
        audited_attempt_ids = {
            item.get("attempt_id")
            for item in audits
            if isinstance(item, Mapping) and item.get("attempt_id")
        }
        audit_id = audit.get("attempt_id")
        if not audit_id or audit_id not in audited_attempt_ids:
            attempt_kind = "USER_RESUME" if run.resume_count else "INITIAL_GENERATION"
            audits.append(_tag_provider_attempt(
                audit,
                attempt_id=audit_id,
                attempt_kind=attempt_kind,
                attempt_index=_provider_attempt_count(audits, stage=stage) + 1,
            ))
        changes: dict[str, Any] = {
            "status": "RUNNING",
            "stage_status": stage_status,
            "audits": audits,
            "error": None,
        }
        if stage == "core_concept":
            stage_status["skill_mechanics"] = "QUEUED"
            changes.update({"core_proposal": proposal, "current_stage": "skill_mechanics"})
        elif stage == "skill_mechanics":
            changes.update({"skill_proposal": proposal})
            if _PRODUCT_WORKBENCH_SCOPE in run.scope:
                stage_status["numeric_constellations"] = "NOT_STARTED"
                changes.update({"status": "SUCCEEDED", "current_stage": "skill_mechanics"})
            else:
                stage_status["numeric_constellations"] = "QUEUED"
                changes.update({"current_stage": "numeric_constellations"})
        elif stage == "numeric_constellations":
            stage_status["compile"] = "QUEUED"
            changes.update({"numeric_proposal": proposal, "current_stage": "compile"})
        else:
            raise ValueError(f"unsupported persisted provider stage: {stage}")
        self._update_generation_run(run_id, **changes)
        if stage == "numeric_constellations":
            self._attach_stage_c_to_authoring_draft(run_id, proposal)

    def _persist_stage_failure(self, run_id: str, failure: _StagedGenerationFailure) -> None:
        run = self._load_generation_run(run_id)
        if failure.audit is not None:
            audits = copy.deepcopy(run.audits)
            audit_id = failure.audit.get("attempt_id")
            existing_ids = {
                item.get("attempt_id")
                for item in audits
                if isinstance(item, Mapping) and item.get("attempt_id")
            }
            if not audit_id or audit_id not in existing_ids:
                attempt_kind = "USER_RESUME" if run.resume_count else "INITIAL_GENERATION"
                audits.append(_tag_provider_attempt(
                    failure.audit,
                    attempt_id=audit_id,
                    attempt_kind=attempt_kind,
                    attempt_index=_provider_attempt_count(audits, stage=failure.stage) + 1,
                ))
                self._update_generation_run(run_id, audits=audits)
                run = self._load_generation_run(run_id)
        if run.cancel_requested:
            stage_name = failure.stage if failure.stage in run.stage_status else run.current_stage
            stage_status = dict(run.stage_status)
            if stage_name in stage_status:
                stage_status[stage_name] = "CANCELLED"
            safe_details = _safe_stage_details(failure.details)
            safe_details["cancelled_before_next_call"] = True
            self._update_generation_run(
                run_id,
                status="CANCELLED",
                current_stage=stage_name,
                stage_status=stage_status,
                error={
                    "code": failure.code,
                    "stage": stage_name,
                    "reason_code": failure.reason_code,
                    "message": "当前阶段结果未通过校验；用户取消后续流程，因此没有发起下一次调用。",
                    "details": safe_details,
                },
            )
            return
        self._persist_run_failure(
            run_id,
            stage=failure.stage,
            code=failure.code,
            message=failure.message,
            details=failure.details,
            reason_code=failure.reason_code,
        )

    def _persist_run_failure(
        self,
        run_id: str,
        *,
        stage: str,
        code: str,
        message: str,
        details: Mapping[str, Any],
        reason_code: str,
    ) -> None:
        run = self._load_generation_run(run_id)
        stage_name = stage if stage in run.stage_status else run.current_stage
        stage_status = dict(run.stage_status)
        if stage_name in stage_status:
            stage_status[stage_name] = "FAILED"
        safe_details = _safe_stage_details(details)
        safe_error = {
            "code": code,
            "stage": stage_name,
            "reason_code": reason_code,
            "message": message,
            "details": safe_details,
        }
        self._update_generation_run(
            run_id,
            status="FAILED",
            current_stage=stage_name,
            stage_status=stage_status,
            error=safe_error,
        )

    def _mark_run_failed_before_provider(
        self,
        run_id: str,
        *,
        stage: str,
        code: str,
        reason_code: str,
    ) -> None:
        self._persist_run_failure(
            run_id,
            stage=stage,
            code=code,
            message="任务没有进入模型调用；请重新检查服务状态后手动发起。",
            details={"provider_call_status": "NOT_CALLED"},
            reason_code=reason_code,
        )

    def _finish_generation_cancelled(
        self,
        run_id: str,
        *,
        provider_call_status: str | None = None,
    ) -> None:
        for _attempt in range(3):
            run = self._load_generation_run(run_id)
            if run.status in {"SUCCEEDED", "FAILED", "CANCELLED"}:
                return
            stage_status = dict(run.stage_status)
            if stage_status.get(run.current_stage) in {"RUNNING", "QUEUED"}:
                stage_status[run.current_stage] = "CANCELLED"
            try:
                with PersistenceUnitOfWork(self.database_path) as unit:
                    unit.combat_skillkit_generation_runs.update(
                        run_id,
                        expected_revision=run.revision,
                        status="CANCELLED",
                        stage_status=stage_status,
                        error={
                            "code": "COMBAT_SKILLKIT_GENERATION_CANCELLED",
                            "stage": run.current_stage,
                            "reason_code": "USER_CANCELLED_REMAINING_STAGES",
                            "message": "用户取消了后续阶段；已完成内容仍保留。",
                            "details": {
                                "provider_call_status": provider_call_status or "UNKNOWN"
                            },
                        },
                    )
                return
            except PersistenceWriteConflictError:
                continue
        raise PersistenceWriteConflictError(
            "Combat SkillKit generation cancellation could not be committed after concurrent updates"
        )

    def _load_generation_run(self, run_id: str) -> Any:
        with PersistenceUnitOfWork(self.database_path) as unit:
            return _get_generation_run(unit, run_id)

    def _update_generation_run(self, run_id: str, **changes: Any) -> Any:
        with PersistenceUnitOfWork(self.database_path) as unit:
            record = _get_generation_run(unit, run_id)
            return unit.combat_skillkit_generation_runs.update(
                run_id,
                expected_revision=record.revision,
                **changes,
            )

    def _restore_resume_failure(self, queued: Any) -> None:
        with PersistenceUnitOfWork(self.database_path) as unit:
            current = unit.combat_skillkit_generation_runs.get(queued.run_id)
            if current.status == "QUEUED":
                stage_status = dict(current.stage_status)
                if stage_status.get(current.current_stage) == "QUEUED":
                    stage_status[current.current_stage] = "FAILED"
                unit.combat_skillkit_generation_runs.update(
                    queued.run_id,
                    expected_revision=current.revision,
                    status="FAILED",
                    stage_status=stage_status,
                    error=queued.error,
                    resume_count=max(0, queued.resume_count - 1),
                )

    def list_characters(self) -> dict[str, Any]:
        try:
            return {"schema_version": "combat-designer-roster/2.0", "characters": self.world.list_characters()}
        except CombatWorldError as error:
            raise _world_error(error) from error

    def get_character(self, character_id: str) -> dict[str, Any]:
        try:
            character = self.world.get_character(character_id)
        except CombatWorldError as error:
            raise _world_error(error) from error
        private_profile_document = self._read_private_profile_document(character_id)
        return {
            "schema_version": "combat-designer-character/2.0",
            "character_id": character.character_id,
            "display_name": character.display_name,
            "source_status": character.source_status,
            "source_fingerprint": character.source_fingerprint,
            "kit": character.kit,
            "character_context": character.context,
            "creative_context_status": _creative_context_status(
                character.character_id,
                character.display_name,
                character.source_fingerprint,
                character.context,
                private_profile_document,
            ),
        }

    def _read_private_profile_document(
        self,
        character_id: str,
        *,
        expected_source_version: str | None = None,
    ) -> dict[str, Any]:
        reader = getattr(self.world, "get_character_profile_document", None)
        if not callable(reader):
            return LocalCharacterProfileGuide.unavailable_result("NOT_CONFIGURED")
        try:
            return reader(
                character_id,
                expected_source_version=expected_source_version,
            )
        except CombatWorldError as error:
            raise _world_error(error) from error

    def list_drafts(self) -> dict[str, Any]:
        with PersistenceUnitOfWork(self.database_path) as unit:
            records = unit.combat_skillkit_drafts.list()
        authoring_records = sorted(
            (
                record for record in records
                if record.schema_version == "combat_authoring_draft_v1"
            ),
            key=lambda record: (record.updated_at, record.revision, record.draft_id),
            reverse=True,
        )
        return {
            "schema_version": "combat-skillkit-drafts/2.0",
            "drafts": [_draft_payload(record) for record in records if record.schema_version == COMBAT_SKILLKIT_V2],
            "authoring_drafts": [
                self._authoring_draft_list_item(record)
                for record in authoring_records
            ],
        }

    @staticmethod
    def _authoring_draft_list_item(record: Any) -> dict[str, Any]:
        """Expose Authoring Draft identity and revision without parsing it as SkillKit V2."""

        draft = CombatAuthoringDraftV1.model_validate(record.payload)
        return {
            "schema_version": "combat-authoring-draft-list-item/1.0",
            "draft_id": record.draft_id,
            "character_id": record.character_id,
            "revision": record.revision,
            "created_at": record.created_at,
            "updated_at": record.updated_at,
            "run_id": draft.run_id or None,
            "character_name": draft.character_name,
            "r_status": draft.r_status,
            "skill_names": {
                slot: skill.name for slot, skill in draft.skills.items()
            },
        }

    def get_authoring_draft(self, run_id: str) -> dict[str, Any] | None:
        with PersistenceUnitOfWork(self.database_path) as unit:
            run = _get_generation_run(unit, run_id)
            records = unit.combat_skillkit_drafts.list()
        for record in records:
            if record.schema_version == "combat_authoring_draft_v1" and record.payload.get("run_id") == run_id:
                return self._authoring_draft_response(run.character_id, record, run=run)
        return None

    def list_authoring_drafts_for_character(self, character_id: str) -> list[dict[str, Any]]:
        """Read saved Authoring Draft snapshots associated with one stable role ID."""

        with PersistenceUnitOfWork(self.database_path) as unit:
            records = unit.combat_skillkit_drafts.list_for_character(character_id)
            record_runs: list[tuple[Any, Any | None]] = []
            for record in records:
                if record.schema_version != "combat_authoring_draft_v1":
                    continue
                run_id = record.payload.get("run_id")
                run = None
                if isinstance(run_id, str) and run_id:
                    try:
                        run = unit.combat_skillkit_generation_runs.get(run_id)
                    except PersistenceRecordNotFoundError:
                        # A saved draft remains recoverable after task history is gone.
                        run = None
                record_runs.append((record, run))
        results = []
        for record, run in record_runs:
            run_id = record.payload.get("run_id")
            result = self._authoring_draft_response(
                character_id,
                record,
                run=run,
                resolve_run=False,
            )
            result["character_id"] = character_id
            result["run_id"] = run_id if isinstance(run_id, str) else None
            result["source_fingerprint"] = record.source_fingerprint
            results.append(result)
        return results

    def get_authoring_draft_by_id(self, draft_id: str) -> dict[str, Any]:
        """Open one persisted Authoring Draft by its own draft ID."""

        with PersistenceUnitOfWork(self.database_path) as unit:
            try:
                record = unit.combat_skillkit_drafts.get(draft_id)
            except PersistenceRecordNotFoundError:
                raise WebApplicationError(
                    "COMBAT_AUTHORING_DRAFT_NOT_FOUND",
                    "没有找到这份已保存的战斗创作草稿。",
                    status_code=404,
                    stage="combat_authoring_draft",
                    retryable=False,
                ) from None
            if record.schema_version != "combat_authoring_draft_v1":
                raise WebApplicationError(
                    "COMBAT_AUTHORING_DRAFT_NOT_FOUND",
                    "所选记录不是战斗创作草稿。",
                    status_code=404,
                    stage="combat_authoring_draft",
                    retryable=False,
                )
            run = None
            run_id = record.payload.get("run_id")
            if isinstance(run_id, str) and run_id:
                try:
                    run = unit.combat_skillkit_generation_runs.get(run_id)
                except PersistenceRecordNotFoundError:
                    run = None
        result = self._authoring_draft_response(
            record.character_id,
            record,
            run=run,
            resolve_run=False,
        )
        result["character_id"] = record.character_id
        result["run_id"] = record.payload.get("run_id")
        result["source_fingerprint"] = record.source_fingerprint
        result["linked_generation_run"] = (
            self._generation_run_payload(run) if run is not None else None
        )
        return result

    def update_authoring_draft_by_id(
        self,
        draft_id: str,
        payload: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Save an Authoring Draft by its durable ID without requiring its AI run."""

        expected_revision = payload.get("expected_revision")
        if isinstance(expected_revision, bool) or not isinstance(expected_revision, int):
            raise _request_error("expected_revision 必须是整数。")
        try:
            draft = CombatAuthoringDraftV1.model_validate(payload.get("draft"))
            if draft.stage_c_proposal is not None:
                numeric_ir_from_payload(draft.stage_c_proposal)
        except ValidationError:
            raise _request_error("创作草稿格式不正确。") from None
        except CreativeIRValidationError:
            raise _request_error("Stage C 数值提案格式不正确。") from None

        current_character = None
        updated_record = None
        try:
            with PersistenceUnitOfWork(self.database_path) as unit:
                try:
                    current = unit.combat_skillkit_drafts.get(draft_id)
                except PersistenceRecordNotFoundError:
                    raise WebApplicationError(
                        "COMBAT_AUTHORING_DRAFT_NOT_FOUND",
                        "没有找到这份已保存的战斗创作草稿。",
                        status_code=404,
                        stage="combat_authoring_draft",
                        retryable=False,
                    ) from None
                if current.schema_version != "combat_authoring_draft_v1":
                    raise WebApplicationError(
                        "COMBAT_AUTHORING_DRAFT_NOT_FOUND",
                        "所选记录不是战斗创作草稿。",
                        status_code=404,
                        stage="combat_authoring_draft",
                        retryable=False,
                    )
                if current.revision != expected_revision:
                    raise _conflict_error("草稿已被其他编辑更新；本次修改未保存，请重新载入。")
                if (
                    draft.run_id != current.payload.get("run_id")
                    or draft.source_artifact_id != current.payload.get("source_artifact_id")
                ):
                    raise _request_error("不能更改草稿的任务或响应来源。")

                try:
                    draft = _prepare_authoring_draft_mechanic_state(
                        CombatAuthoringDraftV1.model_validate(current.payload),
                        draft,
                        payload,
                    )
                except ValueError as error:
                    raise _request_error(str(error)) from None

                candidate = draft.model_dump(mode="json")
                numeric_changed = candidate.get("numeric") != current.payload.get("numeric")
                growth_curve_changed = (
                    candidate.get("standard_growth_curve")
                    != current.payload.get("standard_growth_curve")
                )
                if draft.numeric is not None and (numeric_changed or growth_curve_changed):
                    draft.numeric = expand_authoring_numeric_curve(
                        draft.numeric,
                        draft.standard_growth_curve,
                    )
                previous_finalization = draft.finalization
                draft.finalization = CombatAuthoringFinalizationV1(
                    status="IN_PROGRESS",
                    finalized_at=previous_finalization.finalized_at,
                    finalized_revision=previous_finalization.finalized_revision,
                    source_revision=previous_finalization.source_revision,
                    design_id=previous_finalization.design_id,
                    content_version=previous_finalization.content_version,
                    content_digest=previous_finalization.content_digest,
                )
                updated_record = unit.combat_skillkit_drafts.update(
                    current.draft_id,
                    current.revision,
                    payload=draft.model_dump(mode="json"),
                    source_fingerprint=current.source_fingerprint,
                )
        except PersistenceWriteConflictError:
            raise _conflict_error("草稿已被其他编辑更新，请重新载入。") from None

        assert updated_record is not None
        try:
            current_character = self.world.get_character(updated_record.character_id)
        except CombatWorldError:
            current_character = None
        return self._authoring_draft_response(
            updated_record.character_id,
            updated_record,
            formal_character=current_character,
            resolve_run=False,
        )

    def _authoring_draft_response(
        self,
        character_id: str,
        record: Any,
        *,
        formal_character: Any | None = None,
        run: Any | None = None,
        resolve_run: bool = True,
    ) -> dict[str, Any]:
        if run is None and resolve_run:
            run_id = record.payload.get("run_id")
            if isinstance(run_id, str) and run_id:
                try:
                    run = self._load_generation_run(run_id)
                except PersistenceRecordNotFoundError:
                    run = None
                except WebApplicationError as error:
                    if error.status_code != 404:
                        raise
                    run = None
                except ValueError:
                    run = None
        response = self._authoring_draft_payload(record, audits=run.audits if run is not None else None)
        try:
            character = formal_character or self.world.get_character(character_id)
        except CombatWorldError as error:
            response["formal_design_read_error"] = str(error)
            response["source_compatibility"] = _unavailable_authoring_source_compatibility(
                run, record
            )
            return response
        response["current_formal_combat_design"] = character.kit
        response["canon_finalized"] = _authoring_draft_matches_formal_design(
            record, character.kit
        )
        response["source_compatibility"] = _authoring_source_compatibility(
            run, record, character
        )
        runtime_candidate = self._authoring_runtime_candidate_summary(record, formal_kit=character.kit)
        response["runtime_candidate"] = runtime_candidate
        if runtime_candidate is not None:
            response["runtime_status"] = runtime_candidate["status"]
        response["canon_publication_status"] = (
            "RUNTIME_KIT_WRITTEN" if runtime_candidate and runtime_candidate["canon_written"]
            else "HISTORICAL_AUTHORING_RECORD" if response["canon_finalized"]
            else "NOT_PUBLISHED"
        )
        return response

    def _authoring_runtime_candidate_summary(self, authoring_record: Any, *, formal_kit: Mapping[str, Any] | None = None) -> dict[str, Any] | None:
        """Find a compiled SkillKit by its exact Authoring Draft version link."""

        with PersistenceUnitOfWork(self.database_path) as unit:
            records = unit.combat_skillkit_drafts.list_for_character(
                authoring_record.character_id
            )
        candidates = [
            record for record in records
            if record.schema_version == COMBAT_SKILLKIT_V2
            and isinstance(record.payload.get("authoring_source"), Mapping)
            and record.payload["authoring_source"].get("authoring_draft_id") == authoring_record.draft_id
        ]
        if not candidates:
            return None
        draft = CombatAuthoringDraftV1.model_validate(authoring_record.payload)
        runtime_gaps = _authoring_runtime_gaps(draft)
        runtime_gap_digest = _content_sha256(runtime_gaps) if runtime_gaps else None
        expected_source = None
        if (
            draft.finalization.status == "FINALIZED"
            and draft.finalization.finalized_revision == authoring_record.revision
            and draft.finalization.content_digest
            == _content_sha256(_authoring_canon_snapshot(draft))
            and draft.finalization.runtime_gap_acknowledgement_digest == runtime_gap_digest
        ):
            expected_source = _authoring_runtime_source(draft, authoring_record)
        current_candidates = [
            candidate for candidate in candidates
            if expected_source is not None
            and candidate.payload.get("authoring_source") == expected_source.model_dump(mode="json")
        ]
        source_matches = bool(current_candidates)
        candidate = max(
            current_candidates or candidates,
            key=lambda item: (item.updated_at, item.revision, item.draft_id),
        )
        kit = candidate.payload
        verification = kit.get("validation_metadata", {}).get("mechanism_verification", {})
        verified = (
            isinstance(verification, Mapping)
            and verification.get("verified") is True
        )
        if verified:
            verification = evaluate_combat_skillkit(_validate_kit(kit))["mechanism_verification"]
            verified = verification.get("verified") is True
        verification_status = (
            verification.get("status")
            if isinstance(verification, Mapping)
            else None
        )
        status = "STALE" if not source_matches else "VERIFIED" if verified else (
            "RUNTIME_GAP"
            if verification_status not in {None, "NOT_RUN"}
            else "COMPILED_NOT_VERIFIED"
        )
        return {
            "draft_id": candidate.draft_id,
            "revision": candidate.revision,
            "review_state": candidate.review_state,
            "status": status,
            "design_id": expected_source.design_id if expected_source else None,
            "source_authoring_revision": expected_source.source_revision if expected_source else None,
            "content_digest": expected_source.content_digest if expected_source else None,
            "mechanism_verification": dict(verification) if isinstance(verification, Mapping) else {},
            "canon_written": bool(
                source_matches and verified and formal_kit is not None
                and formal_kit.get("authoring_source") == kit.get("authoring_source")
                and mechanic_content_digest(formal_kit) == mechanic_content_digest(kit)
            ),
        }

    @staticmethod
    def _authoring_draft_payload(record: Any, *, audits: list[Any] | None = None) -> dict[str, Any]:
        draft = CombatAuthoringDraftV1.model_validate(record.payload)
        runtime_gaps = _authoring_runtime_gaps(draft)
        runtime_gap_digest = _content_sha256(runtime_gaps) if runtime_gaps else None
        content_digest = _content_sha256(_authoring_canon_snapshot(draft))
        creative_finalized = (
            draft.finalization.status == "FINALIZED"
            and draft.finalization.finalized_revision == record.revision
            and draft.finalization.content_digest == content_digest
            and draft.finalization.runtime_gap_acknowledgement_digest == runtime_gap_digest
        )
        missing = draft.missing_slots()
        missing_core_concept = not bool(draft.core_concept)
        if missing_core_concept:
            missing.append("core_concept")
        missing_skill_slots = [slot for slot in missing if slot in ALL_SKILL_SLOTS]
        validation_issues: list[dict[str, str]] = []
        for slot in missing_skill_slots:
            skill = draft.skills.get(slot)
            if skill is None:
                validation_issues.append({
                    "field_path": f"skills.{slot}",
                    "rule_code": "FIELD_REQUIRED",
                    "message": f"{slot} 技能尚未生成。",
                })
                continue
            for field, label in (
                ("name", "名称"),
                ("description", "描述"),
                ("trigger", "触发条件"),
            ):
                if not getattr(skill, field).strip():
                    validation_issues.append({
                        "field_path": f"skills.{slot}.{field}",
                        "rule_code": "FIELD_REQUIRED",
                        "message": f"{slot} 技能{label}不能为空。",
                    })
            if not any(action.strip() for action in skill.actions):
                validation_issues.append({
                    "field_path": f"skills.{slot}.actions",
                    "rule_code": "FIELD_REQUIRED",
                    "message": f"{slot} 技能至少需要一项动作。",
                })
        if missing_core_concept:
            validation_issues.append({
                "field_path": "core_concept",
                "rule_code": "FIELD_REQUIRED",
                "message": "角色核心玩法构思尚未保存。",
            })
        constellation_items: dict[str, Any] = {
            item.id: item for item in draft.numeric.constellations
        } if draft.numeric else {}
        constellation_ids = set(constellation_items)
        legacy_constellations = draft.stage_c_proposal.get("constellations", []) if draft.stage_c_proposal else []
        if not constellation_ids and isinstance(legacy_constellations, list):
            constellation_items = {
                item.get("id"): item
                for item in legacy_constellations
                if isinstance(item, Mapping) and isinstance(item.get("id"), str)
            }
            constellation_ids = set(constellation_items)
        has_values = bool(draft.numeric.values) if draft.numeric else bool(draft.stage_c_proposal and draft.stage_c_proposal.get("values"))
        curves_complete = (
            all(_authoring_numeric_curve_is_complete(item) for item in draft.numeric.values)
            if draft.numeric and draft.numeric.values
            else True
        )
        catalog = build_authoring_numeric_catalog(draft, audits)
        numeric_coverage_issues = _authoring_numeric_coverage_issues(draft, reference_catalog=catalog)
        needs_constellations = (
            constellation_ids != {f"C{index}" for index in range(1, 7)}
            or any(
                not str(getattr(item, "name", item.get("name") if isinstance(item, Mapping) else "")).strip()
                or not str(getattr(item, "effect", item.get("effect") if isinstance(item, Mapping) else "")).strip()
                for item in constellation_items.values()
            )
        )
        required_values = any(target.get("eligible", True) and target.get("required") and target.get("fixed_value") is None for target in catalog.targets.values())
        needs_numeric_values = (required_values and not has_values) or not curves_complete or bool(numeric_coverage_issues)
        needs_numeric = needs_numeric_values or needs_constellations
        if needs_constellations:
            for index in range(6):
                constellation_id = f"C{index + 1}"
                item = constellation_items.get(constellation_id)
                item_name = getattr(item, "name", item.get("name", "") if isinstance(item, Mapping) else "")
                item_effect = getattr(item, "effect", item.get("effect", "") if isinstance(item, Mapping) else "")
                if item is None:
                    validation_issues.append({
                        "field_path": f"numeric.constellations[{index}]",
                        "rule_code": "FIELD_REQUIRED",
                        "message": f"{constellation_id} 命座尚未完成。",
                    })
                    continue
                if not str(item_name).strip():
                    validation_issues.append({
                        "field_path": f"numeric.constellations[{index}].name",
                        "rule_code": "FIELD_REQUIRED",
                        "message": f"{constellation_id} 命座名称不能为空。",
                    })
                if not str(item_effect).strip():
                    validation_issues.append({
                        "field_path": f"numeric.constellations[{index}].effect",
                        "rule_code": "FIELD_REQUIRED",
                        "message": f"{constellation_id} 命座效果不能为空。",
                    })
        for item in constellation_items.values():
            for rule_issue in _authoring_constellation_rule_issues(
                item,
                include_r=draft.r_status == "DEFINED",
            ):
                validation_issues.append({
                    "field_path": rule_issue["field_path"],
                    "rule_code": rule_issue["code"],
                    "message": rule_issue["message"],
                })
        if not has_values and needs_numeric_values:
            validation_issues.append({
                "field_path": "numeric.values",
                "rule_code": "FIELD_REQUIRED",
                "message": "尚未设计技能与命座的数值参数。",
            })
        elif draft.numeric is not None:
            for item in draft.numeric.values:
                if not _authoring_numeric_curve_is_complete(item):
                    validation_issues.append({
                        "field_path": f"numeric.values.{item.authoring_id}",
                        "rule_code": "FIELD_REQUIRED",
                        "message": f"{item.label} 的成长锚点不完整；需要补齐后重新校验。",
                    })
        validation_issues.extend(numeric_coverage_issues)
        return {
            "draft_id": record.draft_id,
            "revision": record.revision,
            "created_at": record.created_at,
            "updated_at": record.updated_at,
            "draft": draft.model_dump(mode="json"),
            "draft_status": "PARTIAL_DRAFT" if missing else "COMPLETE_DRAFT",
            "missing_slots": missing,
            "product_status": "NEEDS_AI_COMPLETION" if missing or needs_numeric else "COMPLETE_DRAFT",
            "completion_plan": {
                "missing_core_concept": missing_core_concept,
                "missing_skill_slots": missing_skill_slots,
                "needs_constellations": needs_constellations,
                "needs_numeric_values": needs_numeric_values,
                "needs_numeric": needs_numeric,
            },
            "validation": {
                "contract": "combat_authoring_draft_v1",
                "status": "PASSED" if not validation_issues else "INCOMPLETE",
                "revision": record.revision,
                "issues": validation_issues,
            },
            "numeric_target_catalog": catalog.prompt_value(),
            "mechanism_status": "WITH_GAPS" if draft.mechanism_gap or draft.mechanism_notes else "NOT_RUN",
            "typed_mechanic_sync": {
                "skills": {
                    slot: authoring_skill_mechanic_status(skill)
                    for slot, skill in draft.skills.items()
                },
                "states": (
                    "MISSING" if draft.typed_states is None
                    else "CURRENT" if authoring_states_binding_fingerprint(draft) == draft.typed_states_binding_fingerprint
                    else "NEEDS_REVIEW"
                ),
                "generic_program": authoring_mechanic_program_status(draft),
                "approved_mechanic_decisions_persisted": bool(draft.approved_mechanic_decisions),
            },
            "creative_status": "FINALIZED" if creative_finalized else "DRAFT",
            "creative_finalized": creative_finalized,
            "runtime_gaps": runtime_gaps,
            "runtime_gap_digest": runtime_gap_digest,
            "runtime_status": "NOT_COMPILED" if creative_finalized else "NOT_FINALIZED",
            "canon_finalized": False,
            "canon_publication_status": "NOT_PUBLISHED",
            "current_formal_combat_design": None,
            "formal_design_read_error": None,
        }

    def _capture_authoring_draft(self, run: Any, payload: Mapping[str, Any], source_artifact_id: str | None = None) -> dict[str, Any] | None:
        draft = extract_authoring_draft(payload, run.run_id, source_artifact_id=source_artifact_id, core_concept=run.core_proposal, base_kit=run.base_kit)
        draft.creative_brief = run.brief
        curve = run.base_kit.get("_numeric_growth_curve_snapshot")
        if isinstance(curve, Mapping):
            draft.standard_growth_curve = copy.deepcopy(dict(curve))
        if not draft.skills:
            return None
        with PersistenceUnitOfWork(self.database_path) as unit:
            for current in unit.combat_skillkit_drafts.list():
                if current.schema_version == draft.schema_version and current.payload.get("run_id") == run.run_id:
                    return self._authoring_draft_payload(current)
            record = unit.combat_skillkit_drafts.create(
                run.character_id, draft.schema_version, run.source_fingerprint, draft.model_dump(mode="json")
            )
        return self._authoring_draft_payload(record)

    def _merge_missing_authoring_skills(self, run: Any, payload: Mapping[str, Any]) -> None:
        """An accepted repair may fill absent slots, never replace saved edits."""

        with PersistenceUnitOfWork(self.database_path) as unit:
            self._merge_missing_authoring_skills_in_unit(unit, run, payload)

    def _merge_missing_authoring_skills_in_unit(
        self,
        unit: Any,
        run: Any,
        payload: Mapping[str, Any],
    ) -> None:
        """Merge accepted Stage B slots atomically with the task that accepted them."""

        incoming = extract_authoring_draft(payload, run.run_id, core_concept=run.core_proposal, base_kit=run.base_kit)
        try:
            typed_mechanics = CombatSkillKitMechanicIRV2.model_validate(payload)
        except ValidationError as error:
            raise ValueError("已接受的 Stage B 结果不能恢复为 Skill IR V2；Authoring Draft 未更新。") from error
        incoming = _bind_authoring_stage_b_snapshot(incoming, typed_mechanics)
        curve = run.base_kit.get("_numeric_growth_curve_snapshot")
        if isinstance(curve, Mapping):
            incoming.standard_growth_curve = copy.deepcopy(dict(curve))
        for record in unit.combat_skillkit_drafts.list():
            if record.schema_version != incoming.schema_version or record.payload.get("run_id") != run.run_id:
                continue
            draft = CombatAuthoringDraftV1.model_validate(record.payload)
            additions = {slot: skill for slot, skill in incoming.skills.items() if slot not in draft.skills}
            if additions:
                draft.skills.update(additions)
            draft = _bind_authoring_stage_b_snapshot(draft, typed_mechanics)
            if additions or draft.model_dump(mode="json") != record.payload:
                unit.combat_skillkit_drafts.update(
                    record.draft_id,
                    record.revision,
                    payload=draft.model_dump(mode="json"),
                    source_fingerprint=record.source_fingerprint,
                )
            return
        if incoming.skills:
            unit.combat_skillkit_drafts.create(
                run.character_id,
                incoming.schema_version,
                run.source_fingerprint,
                incoming.model_dump(mode="json"),
            )

    def _attach_stage_c_to_authoring_draft(self, run_id: str, proposal: Mapping[str, Any]) -> None:
        """Keep the accepted numeric proposal with the editable draft, without replacing edits."""
        with PersistenceUnitOfWork(self.database_path) as unit:
            for record in unit.combat_skillkit_drafts.list():
                if record.schema_version != "combat_authoring_draft_v1" or record.payload.get("run_id") != run_id:
                    continue
                draft = CombatAuthoringDraftV1.model_validate(record.payload)
                if draft.stage_c_proposal is None and draft.numeric is None:
                    draft.stage_c_proposal = copy.deepcopy(dict(proposal))
                    unit.combat_skillkit_drafts.update(record.draft_id, record.revision, payload=draft.model_dump(mode="json"), source_fingerprint=record.source_fingerprint)
                return

    def _attach_compiled_authoring_curves(self, run_id: str, kit: Mapping[str, Any]) -> None:
        skills = kit.get("skills")
        if not isinstance(skills, Mapping):
            return
        expanded: dict[str, dict[str, list[Decimal]]] = {}
        for slot, skill in skills.items():
            level_scaling = skill.get("level_scaling") if isinstance(skill, Mapping) else None
            if not isinstance(level_scaling, Mapping):
                continue
            curves = {key: [Decimal(str(value)) for value in values] for key, values in level_scaling.items() if isinstance(key, str) and isinstance(values, list) and len(values) == MAX_SKILL_LEVEL}
            if curves:
                expanded[str(slot)] = curves
        with PersistenceUnitOfWork(self.database_path) as unit:
            for record in unit.combat_skillkit_drafts.list():
                if record.schema_version != "combat_authoring_draft_v1" or record.payload.get("run_id") != run_id:
                    continue
                draft = CombatAuthoringDraftV1.model_validate(record.payload)
                draft.skill_growth_curves = expanded
                unit.combat_skillkit_drafts.update(record.draft_id, record.revision, payload=draft.model_dump(mode="json"), source_fingerprint=record.source_fingerprint)
                return

    def recover_authoring_draft(self, run_id: str, artifact_id: str | None = None) -> dict[str, Any]:
        run = self._load_generation_run(run_id)
        details = run.error.get("details", {}) if isinstance(run.error, Mapping) else {}
        allowed = {details.get("diagnostic_artifact_id"), details.get("source_artifact_id")}
        selected = artifact_id or details.get("source_artifact_id") or details.get("diagnostic_artifact_id")
        if not isinstance(selected, str) or selected not in allowed or self.response_artifact_store is None:
            raise _request_error("没有可用的阶段 B 响应工件。")
        try:
            artifact = self.response_artifact_store.load(selected, expected_run_id=run_id, preserve_expired=True, allow_expired=True)
        except StageResponseArtifactError as error:
            raise _request_error(f"无法读取响应工件：{error.reason_code}") from None
        if artifact.get("stage") != "skill_mechanics" or artifact.get("truncated"):
            raise _request_error("该工件不是完整的阶段 B 结构化响应。")
        response = artifact.get("structured_output")
        if not isinstance(response, Mapping):
            raise _request_error("该工件没有可恢复的结构化内容。")
        result = self._capture_authoring_draft(run, response, selected)
        if result is None:
            raise _request_error("响应中没有可恢复的技能内容。")
        return self.get_authoring_draft(run_id) or result

    def update_authoring_draft(self, run_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        existing = self.get_authoring_draft(run_id)
        if existing is None:
            raise _request_error("创作草稿不存在。")
        run = self._load_generation_run(run_id)
        try:
            current_character = self.world.get_character(run.character_id)
        except CombatWorldError:
            current_character = None
        try:
            draft = CombatAuthoringDraftV1.model_validate(payload.get("draft"))
            if draft.stage_c_proposal is not None:
                numeric_ir_from_payload(draft.stage_c_proposal)
        except ValidationError:
            raise _request_error("创作草稿格式不正确。") from None
        except CreativeIRValidationError:
            raise _request_error("Stage C 数值提案格式不正确。") from None
        if draft.run_id != run_id or draft.source_artifact_id != existing["draft"]["source_artifact_id"]:
            raise _request_error("不能更改草稿来源。")
        accepted_numeric_attempt_id = payload.get("accepted_numeric_proposal_id")
        accepted_numeric_value_ids = payload.get("accepted_numeric_value_ids")
        if accepted_numeric_attempt_id is not None:
            if not isinstance(accepted_numeric_attempt_id, str) or not re.fullmatch(r"[a-f0-9]{32}", accepted_numeric_attempt_id):
                raise _request_error("数值提案标识不正确。")
            if (
                not isinstance(accepted_numeric_value_ids, list)
                or not accepted_numeric_value_ids
                or len(accepted_numeric_value_ids) > 80
                or any(not isinstance(item, str) or not re.fullmatch(r"[a-z][a-z0-9_]{1,79}", item) for item in accepted_numeric_value_ids)
            ):
                raise _request_error("接受的数值参数列表不正确。")
        elif accepted_numeric_value_ids is not None:
            raise _request_error("必须同时指定数值提案标识。")
        revision = payload.get("expected_revision")
        if isinstance(revision, bool) or not isinstance(revision, int):
            raise _request_error("expected_revision 必须是整数。")
        try:
            with PersistenceUnitOfWork(self.database_path) as unit:
                current = unit.combat_skillkit_drafts.get(existing["draft_id"])
                candidate = draft.model_dump(mode="json")
                if revision != current.revision:
                    base = payload.get("base_draft")
                    if not isinstance(base, Mapping):
                        raise PersistenceWriteConflictError("draft changed without a merge base")
                    merged = copy.deepcopy(current.payload)
                    for key, proposed_value in candidate.items():
                        base_value = base.get(key)
                        current_value = current.payload.get(key)
                        if proposed_value == base_value:
                            continue
                        if key == "skills" and isinstance(proposed_value, Mapping) and isinstance(base_value, Mapping) and isinstance(current_value, Mapping):
                            skills = dict(current_value)
                            for slot in set(proposed_value) | set(base_value):
                                if proposed_value.get(slot) == base_value.get(slot):
                                    continue
                                if current_value.get(slot) != base_value.get(slot):
                                    raise PersistenceWriteConflictError("the same skill was edited concurrently")
                                if slot in proposed_value:
                                    skills[slot] = proposed_value[slot]
                                else:
                                    skills.pop(slot, None)
                            merged["skills"] = skills
                        else:
                            if current_value != base_value:
                                raise PersistenceWriteConflictError("the same authoring field was edited concurrently")
                            merged[key] = proposed_value
                    candidate = CombatAuthoringDraftV1.model_validate(merged).model_dump(mode="json")
                    revision = current.revision
                    draft = CombatAuthoringDraftV1.model_validate(candidate)
                if accepted_numeric_attempt_id:
                    current_model = CombatAuthoringDraftV1.model_validate(current.payload)
                    old = current_model.model_dump(mode="json", exclude={"numeric", "finalization"})
                    submitted = draft.model_dump(mode="json", exclude={"numeric", "finalization"})
                    if submitted != old:
                        raise _conflict_error("接受数值时不能同时改写技能、状态或其他机制。")
                    previous_numeric = current_model.numeric or CombatAuthoringNumericIRV1()
                    submitted_numeric = draft.numeric or CombatAuthoringNumericIRV1()
                    if (
                        submitted_numeric.constellations != previous_numeric.constellations
                        or submitted_numeric.rotations != previous_numeric.rotations
                    ):
                        raise _conflict_error("接受数值时不能同时改写命座或输出循环。")
                    old_unselected = {
                        entry.authoring_id: entry
                        for entry in previous_numeric.values
                        if entry.authoring_id not in accepted_numeric_value_ids
                    }
                    new_unselected = {
                        entry.authoring_id: entry
                        for entry in submitted_numeric.values
                        if entry.authoring_id not in accepted_numeric_value_ids
                    }
                    if old_unselected != new_unselected:
                        raise _conflict_error("请求包含未选择审核的数值修改；草稿没有更新。")
                try:
                    live_run = _get_generation_run(unit, run_id)
                    draft, reviewed_slot = _apply_accepted_skill_proposal_structure(
                        CombatAuthoringDraftV1.model_validate(current.payload),
                        draft,
                        live_run.audits,
                        current.revision,
                    )
                    draft = _prepare_authoring_draft_mechanic_state(
                        CombatAuthoringDraftV1.model_validate(current.payload),
                        draft,
                        payload,
                        reviewed_skill_slot=reviewed_slot,
                    )
                except ValueError as error:
                    raise _request_error(str(error)) from None
                candidate = draft.model_dump(mode="json")
                # Re-expanding derived 1–15 curves after a skill or name edit can
                # overwrite saved level values even though the user never touched
                # numeric design. Preserve the stored projection unless its source
                # values or the selected growth curve actually changed.
                numeric_changed = candidate.get("numeric") != current.payload.get("numeric")
                growth_curve_changed = (
                    candidate.get("standard_growth_curve")
                    != current.payload.get("standard_growth_curve")
                )
                if draft.numeric is not None and (numeric_changed or growth_curve_changed):
                    live_run = _get_generation_run(unit, run_id)
                    catalog = build_authoring_numeric_catalog(CombatAuthoringDraftV1.model_validate(current.payload), live_run.audits)
                    if accepted_numeric_attempt_id:
                        current_model = CombatAuthoringDraftV1.model_validate(current.payload)
                        selected = CombatAuthoringNumericIRV1(values=[entry for entry in draft.numeric.values if entry.authoring_id in accepted_numeric_value_ids])
                        selected, errors = catalog.resolve(selected)
                        if errors:
                            raise _conflict_error("数值目标、来源或单位已失效；草稿没有更新。")
                        by_id = {entry.authoring_id: entry for entry in selected.values}
                        draft.numeric = draft.numeric.model_copy(update={"values": [by_id.get(entry.authoring_id, entry) for entry in draft.numeric.values]})
                    draft.numeric = catalog.expand(draft.numeric, draft.standard_growth_curve)
                candidate = draft.model_dump(mode="json")
                draft = CombatAuthoringDraftV1.model_validate(candidate)
                # Any explicit draft save reopens a finalized design. Sign-off
                # never silently survives a later content or editor update.
                previous_finalization = draft.finalization
                draft.finalization = CombatAuthoringFinalizationV1(
                    status="IN_PROGRESS",
                    finalized_at=previous_finalization.finalized_at,
                    finalized_revision=previous_finalization.finalized_revision,
                    source_revision=previous_finalization.source_revision,
                    design_id=previous_finalization.design_id,
                    content_version=previous_finalization.content_version,
                    content_digest=previous_finalization.content_digest,
                )
                candidate = draft.model_dump(mode="json")
                source_fingerprint = current.source_fingerprint
                if current_character is not None and _authoring_source_compatibility(
                    run, current, current_character
                )["can_reassociate"]:
                    source_fingerprint = current_character.source_fingerprint
                record = unit.combat_skillkit_drafts.update(
                    current.draft_id,
                    revision,
                    payload=candidate,
                    source_fingerprint=source_fingerprint,
                )
                self._mark_authoring_proposals_applied(
                    unit,
                    run_id,
                    record,
                    accepted_numeric_attempt_id=accepted_numeric_attempt_id,
                    accepted_numeric_value_ids=accepted_numeric_value_ids,
                )
        except PersistenceWriteConflictError:
            raise _conflict_error("草稿已被其他编辑更新，请重新载入。") from None
        return self._authoring_draft_response(
            run.character_id, record, formal_character=current_character, run=self._load_generation_run(run_id)
        )

    def upgrade_authoring_c3(self, run_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Upgrade only the saved C3 fields and safely rebind compatible sources."""

        expected_revision = payload.get("expected_revision")
        if isinstance(expected_revision, bool) or not isinstance(expected_revision, int):
            raise _request_error("expected_revision 必须是整数。")
        run = self._load_generation_run(run_id)
        try:
            current_character = self.world.get_character(run.character_id)
        except CombatWorldError:
            current_character = None

        try:
            with PersistenceUnitOfWork(self.database_path) as unit:
                current = next(
                    (
                        item for item in unit.combat_skillkit_drafts.list()
                        if item.schema_version == "combat_authoring_draft_v1"
                        and item.payload.get("run_id") == run_id
                    ),
                    None,
                )
                if current is None:
                    raise _request_error("创作草稿不存在；没有修改正式 Canon。")
                if current.revision != expected_revision:
                    raise _conflict_error("草稿已被其他编辑更新；C3 没有修改，请重新载入。")

                draft = CombatAuthoringDraftV1.model_validate(current.payload)
                candidate = copy.deepcopy(current.payload)
                include_r = draft.r_status == "DEFINED"
                effect, skill_slots = _authoring_c3_rule_values(include_r)
                progression = {
                    "skill_level_bonus": CONSTELLATION_3_SKILL_LEVEL_BONUS,
                    "skill_slots": skill_slots,
                }
                numeric = candidate.get("numeric")
                target_collection = (
                    numeric.get("constellations")
                    if isinstance(numeric, dict)
                    else None
                )
                if not isinstance(target_collection, list):
                    legacy = candidate.get("stage_c_proposal")
                    target_collection = (
                        legacy.get("constellations")
                        if isinstance(legacy, dict)
                        else None
                    )
                c3 = next(
                    (
                        item for item in target_collection or []
                        if isinstance(item, dict) and item.get("id") == "C3"
                    ),
                    None,
                )
                if c3 is None:
                    raise _request_error("草稿中没有已保存的 C3；没有修改技能、数值或 Canon。")
                # Keep the historic display name and every field outside C3's
                # deterministic effect/level structure byte-for-byte in SQLite.
                c3["effect"] = effect
                c3["progression_modifiers"] = progression
                previous_finalization = draft.finalization
                candidate["finalization"] = CombatAuthoringFinalizationV1(
                    status="IN_PROGRESS",
                    finalized_at=previous_finalization.finalized_at,
                    finalized_revision=previous_finalization.finalized_revision,
                    source_revision=previous_finalization.source_revision,
                    design_id=previous_finalization.design_id,
                    content_version=previous_finalization.content_version,
                    content_digest=previous_finalization.content_digest,
                ).model_dump(mode="json")
                CombatAuthoringDraftV1.model_validate(candidate)

                source_fingerprint = current.source_fingerprint
                if current_character is not None and _authoring_source_compatibility(
                    run, current, current_character
                )["can_reassociate"]:
                    source_fingerprint = current_character.source_fingerprint
                updated = unit.combat_skillkit_drafts.update(
                    current.draft_id,
                    current.revision,
                    payload=candidate,
                    source_fingerprint=source_fingerprint,
                )
        except PersistenceWriteConflictError:
            raise _conflict_error("草稿已被其他编辑更新；C3 没有修改，请重新载入。") from None

        return self._authoring_draft_response(
            run.character_id,
            updated,
            formal_character=current_character,
            run=run,
        )

    def finalize_authoring_draft(self, run_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Finalize a reviewed design in its durable Authoring Draft record."""

        with PersistenceUnitOfWork(self.database_path) as unit:
            run = _get_generation_run(unit, run_id)
            record = next(
                (
                    item for item in unit.combat_skillkit_drafts.list()
                    if item.schema_version == "combat_authoring_draft_v1"
                    and item.payload.get("run_id") == run_id
                ),
                None,
            )
        if record is None:
            raise _request_error("创作草稿不存在；正式角色资料未修改。")
        return self.finalize_authoring_draft_by_id(record.draft_id, payload, run=run)

    def finalize_authoring_draft_by_id(
        self,
        draft_id: str,
        payload: Mapping[str, Any],
        *,
        run: Any | None = None,
    ) -> dict[str, Any]:
        """Record creative sign-off without writing the Canon Runtime SkillKit."""

        revision = payload.get("expected_revision")
        if isinstance(revision, bool) or not isinstance(revision, int) or revision < 1:
            raise _request_error("定稿请求缺少有效的草稿修订号。")

        try:
            with PersistenceUnitOfWork(self.database_path) as unit:
                try:
                    current = unit.combat_skillkit_drafts.get(draft_id)
                except PersistenceRecordNotFoundError:
                    raise WebApplicationError(
                        "COMBAT_AUTHORING_DRAFT_NOT_FOUND",
                        "没有找到这份已保存的战斗创作草稿。",
                        status_code=404,
                        stage="combat_authoring_draft",
                        retryable=False,
                    ) from None
                if current.schema_version != "combat_authoring_draft_v1":
                    raise _request_error("所选记录不是战斗创作草稿。")
                if current.revision != revision:
                    raise _conflict_error("草稿已更新，请重新载入后再确认创作定稿。")

                draft = CombatAuthoringDraftV1.model_validate(current.payload)
                snapshot = _authoring_canon_snapshot(draft)
                content_digest = _content_sha256(snapshot)
                runtime_gaps = _authoring_runtime_gaps(draft)
                runtime_gap_digest = _content_sha256(runtime_gaps) if runtime_gaps else None
                already_finalized = (
                    draft.finalization.status == "FINALIZED"
                    and draft.finalization.finalized_revision == current.revision
                    and draft.finalization.content_digest == content_digest
                    and draft.finalization.runtime_gap_acknowledgement_digest == runtime_gap_digest
                )
                if already_finalized:
                    saved_record = current
                else:
                    if run is None:
                        run_id = draft.run_id
                        if run_id:
                            try:
                                run = unit.combat_skillkit_generation_runs.get(run_id)
                            except PersistenceRecordNotFoundError:
                                run = None

                    try:
                        character = self.world.get_character(current.character_id)
                    except CombatWorldError as error:
                        raise _world_error(error) from error
                    if current.source_fingerprint != character.source_fingerprint:
                        raise _conflict_error(
                            "正式角色资料已变化；草稿保持不变，请基于最新版本重新审核。"
                        )

                    audits = run.audits if run is not None else None
                    reference_catalog = build_authoring_numeric_catalog(draft, audits)
                    issues = _authoring_finalization_issues(
                        draft,
                        reference_catalog=reference_catalog,
                    )
                    if run is not None and run.status in {"QUEUED", "RUNNING"}:
                        issues.append({
                            "field_path": "generation_run",
                            "rule_code": "GENERATION_STILL_ACTIVE",
                            "message": "当前 AI 操作仍在运行；等待结果并完成审核后再定稿。",
                        })
                    if run is not None:
                        run_payload = self._generation_run_payload(run)
                        for proposal_key, label in (
                            ("authoring_skill_proposals", "技能 AI 提案仍待接受或拒绝。"),
                            ("authoring_numeric_proposal", "数值或命座 AI 提案仍待接受或拒绝。"),
                            ("authoring_name_proposals", "名称 AI 提案仍待逐项接受或拒绝。"),
                        ):
                            pending = run_payload.get(proposal_key)
                            numeric_proposal_is_resolved = (
                                proposal_key == "authoring_numeric_proposal"
                                and isinstance(pending, Mapping)
                                and pending.get("status") in {"APPLIED", "RESOLVED"}
                            )
                            if pending and not numeric_proposal_is_resolved:
                                issues.append({
                                    "field_path": "review.pending_proposals",
                                    "rule_code": "PROPOSAL_REVIEW_REQUIRED",
                                    "message": label,
                                })
                    if issues:
                        raise WebApplicationError(
                            "COMBAT_AUTHORING_DRAFT_INCOMPLETE",
                            "当前作品还有未完成、结构不同步或未审核内容；创作定稿未保存。",
                            status_code=422,
                            stage="human_review",
                            retryable=False,
                            details={"issues": issues, "draft_revision": current.revision},
                        )

                    if runtime_gaps and payload.get("accept_runtime_gaps") is not True:
                        raise WebApplicationError(
                            "COMBAT_AUTHORING_RUNTIME_GAP_ACK_REQUIRED",
                            "创作内容已完整，但 Runtime 缺口需要由用户明确接受后才能创作定稿。",
                            status_code=422,
                            stage="human_review",
                            retryable=False,
                            details={
                                "runtime_gaps": runtime_gaps,
                                "runtime_gap_digest": runtime_gap_digest,
                                "draft_revision": current.revision,
                            },
                        )

                    design_id = draft.finalization.design_id or f"combat-design-{uuid4().hex}"
                    content_version = (draft.finalization.content_version or 0) + 1
                    finalized_at = datetime.now(timezone.utc).isoformat()
                    draft.finalization = CombatAuthoringFinalizationV1(
                        status="FINALIZED",
                        finalized_at=finalized_at,
                        finalized_revision=current.revision + 1,
                        source_revision=current.revision,
                        design_id=design_id,
                        content_version=content_version,
                        content_digest=content_digest,
                        runtime_gap_acknowledgement_digest=runtime_gap_digest,
                    )
                    saved_record = unit.combat_skillkit_drafts.update(
                        current.draft_id,
                        current.revision,
                        payload=draft.model_dump(mode="json"),
                        source_fingerprint=current.source_fingerprint,
                    )
        except PersistenceWriteConflictError:
            raise _conflict_error("草稿已被其他编辑更新；创作定稿没有覆盖新内容。") from None

        current_character = None
        try:
            current_character = self.world.get_character(saved_record.character_id)
        except CombatWorldError:
            current_character = None
        response = self._authoring_draft_response(
            saved_record.character_id,
            saved_record,
            formal_character=current_character,
            run=run,
            resolve_run=False,
        )
        response["idempotent_replay"] = already_finalized
        return response

    def compile_authoring_draft_by_id(
        self,
        draft_id: str,
        payload: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Compile a finalized Authoring Draft into the existing SkillKit draft store."""

        expected_revision = payload.get("expected_revision")
        if isinstance(expected_revision, bool) or not isinstance(expected_revision, int):
            raise _request_error("编译请求缺少有效的 Authoring Draft 修订号。")
        with PersistenceUnitOfWork(self.database_path) as unit:
            try:
                record = unit.combat_skillkit_drafts.get(draft_id)
            except PersistenceRecordNotFoundError:
                raise WebApplicationError(
                    "COMBAT_AUTHORING_DRAFT_NOT_FOUND",
                    "没有找到这份已保存的战斗创作草稿。",
                    status_code=404,
                    stage="combat_authoring_draft",
                    retryable=False,
                ) from None
        if record.schema_version != "combat_authoring_draft_v1":
            raise _request_error("所选记录不是战斗创作草稿。")
        if record.revision != expected_revision:
            raise _conflict_error("创作草稿已更新；请重新载入后再编译。")

        draft = CombatAuthoringDraftV1.model_validate(record.payload)
        content_digest = _content_sha256(_authoring_canon_snapshot(draft))
        runtime_gaps = _authoring_runtime_gaps(draft)
        runtime_gap_digest = _content_sha256(runtime_gaps) if runtime_gaps else None
        if (
            draft.finalization.status != "FINALIZED"
            or draft.finalization.finalized_revision != record.revision
            or draft.finalization.content_digest != content_digest
            or draft.finalization.runtime_gap_acknowledgement_digest != runtime_gap_digest
        ):
            raise _conflict_error("当前草稿尚无与本修订匹配的创作定稿；请先完成创作审核。")

        try:
            character = self.world.get_character(record.character_id)
        except CombatWorldError as error:
            raise _world_error(error) from error
        if character.source_fingerprint != record.source_fingerprint:
            raise _conflict_error("正式角色来源已变化；当前创作定稿保留，但不能编译为旧来源的 Runtime 候选。")

        finalization_issues = _authoring_finalization_issues(draft)
        if finalization_issues:
            raise WebApplicationError(
                "COMBAT_AUTHORING_DRAFT_INCOMPLETE",
                "创作定稿的结构或数值在当前版本下不再完整；原定稿保持不变。",
                status_code=422,
                stage="combat_compile",
                retryable=False,
                details={"issues": finalization_issues, "draft_revision": record.revision},
            )

        try:
            concept = concept_ir_from_payload(dict(draft.core_concept or {}))
            mechanics = _authoring_mechanics_from_draft(draft)
            validate_mechanics_against_concept(concept, mechanics)
            if draft.numeric is None:
                raise CreativeIRValidationError("AUTHORING_NUMERIC_MISSING", ["numeric"])
            catalog = build_authoring_numeric_catalog(draft)
            bound_numeric, reference_errors = catalog.resolve(draft.numeric)
            if reference_errors:
                raise WebApplicationError(
                    "COMBAT_AUTHORING_NUMERIC_REFERENCE_INVALID",
                    "数值仍有目标、来源或单位未能确定；创作定稿已保留，未创建 Runtime 候选。",
                    status_code=422,
                    stage="combat_compile",
                    retryable=False,
                    details={"issues": reference_errors, "draft_revision": record.revision},
                )
            runtime_numeric = authoring_numeric_ir_to_skillkit_numeric_ir_v2(
                bound_numeric,
                concept,
                mechanics,
                standard_growth_curve=draft.standard_growth_curve,
            )
            base_kit = copy.deepcopy(character.kit)
            if isinstance(draft.standard_growth_curve, Mapping):
                base_kit["_numeric_growth_curve_snapshot"] = copy.deepcopy(
                    dict(draft.standard_growth_curve)
                )
            compiled = compile_creative_ir_to_skillkit_v2(
                concept,
                mechanics,
                runtime_numeric,
                base_kit=base_kit,
            )
            source = _authoring_runtime_source(draft, record)
            compiled = CombatSkillKitV2.model_validate({
                **compiled.model_dump(mode="json"),
                "authoring_source": source.model_dump(mode="json"),
            })
        except WebApplicationError:
            raise
        except CreativeIRValidationError as error:
            raise WebApplicationError(
                "COMBAT_AUTHORING_RUNTIME_COMPILE_FAILED",
                "当前创作定稿无法按现有 Typed IR 与 Runtime 契约编译；定稿保持不变。",
                status_code=422,
                stage="combat_compile",
                retryable=False,
                details={
                    "reason_code": error.reason_code,
                    "field_paths": list(error.field_paths),
                    "draft_revision": record.revision,
                },
            ) from error
        except (ValidationError, TypeError, ValueError, KeyError) as error:
            raise WebApplicationError(
                "COMBAT_AUTHORING_RUNTIME_COMPILE_FAILED",
                "编译输入结构不完整或与当前 Runtime 契约不匹配；创作定稿保持不变。",
                status_code=422,
                stage="combat_compile",
                retryable=False,
                details={"reason": str(error)[:240], "draft_revision": record.revision},
            ) from error

        try:
            latest_character = self.world.get_character(record.character_id)
        except CombatWorldError as error:
            raise _world_error(error) from error
        if latest_character.source_fingerprint != record.source_fingerprint:
            raise _conflict_error("正式角色来源在编译期间发生变化；没有创建 Runtime 候选。")

        kit_payload = compiled.model_dump(mode="json")
        try:
            with PersistenceUnitOfWork(self.database_path) as unit:
                latest = unit.combat_skillkit_drafts.get(draft_id)
                if latest.revision != expected_revision:
                    raise _conflict_error("创作草稿在编译期间发生变化；没有创建 Runtime 候选。")
                latest_draft = CombatAuthoringDraftV1.model_validate(latest.payload)
                latest_digest = _content_sha256(_authoring_canon_snapshot(latest_draft))
                if (
                    latest_draft.finalization.status != "FINALIZED"
                    or latest_draft.finalization.finalized_revision != latest.revision
                    or latest_draft.finalization.content_digest != latest_digest
                    or latest_digest != content_digest
                ):
                    raise _conflict_error("创作定稿在编译期间已失效；没有创建 Runtime 候选。")
                if latest.source_fingerprint != record.source_fingerprint:
                    raise _conflict_error("草稿来源在编译期间已变化；没有创建 Runtime 候选。")
                source_payload = source.model_dump(mode="json")
                existing = next((
                    item for item in unit.combat_skillkit_drafts.list_for_character(record.character_id)
                    if item.schema_version == COMBAT_SKILLKIT_V2
                    and item.payload.get("authoring_source") == source_payload
                ), None)
                runtime_record = existing or unit.combat_skillkit_drafts.create(
                    record.character_id,
                    COMBAT_SKILLKIT_V2,
                    record.source_fingerprint,
                    kit_payload,
                )
        except PersistenceWriteConflictError:
            raise _conflict_error("创作草稿已并发更新；没有创建 Runtime 候选。") from None

        return {
            "schema_version": "combat-authoring-runtime-compile/1.0",
            "authoring_draft_id": record.draft_id,
            "authoring_draft_revision": record.revision,
            "runtime_draft": _draft_payload(runtime_record),
            "runtime_status": "COMPILED_NOT_VERIFIED",
            "idempotent_replay": existing is not None,
        }

    @staticmethod
    def _mark_authoring_proposals_applied(
        unit: Any,
        run_id: str,
        record: Any,
        *,
        accepted_numeric_attempt_id: str | None = None,
        accepted_numeric_value_ids: list[str] | None = None,
    ) -> None:
        """Record successful AI proposals after their content reaches the draft."""

        run = _get_generation_run(unit, run_id)
        audits = copy.deepcopy(run.audits)
        payload = record.payload
        skills = payload.get("skills", {}) if isinstance(payload, Mapping) else {}
        if not isinstance(skills, Mapping):
            skills = {}
        changed = False

        if accepted_numeric_attempt_id is not None:
            audit = next((item for item in audits if isinstance(item, dict) and item.get("attempt_id") == accepted_numeric_attempt_id), None)
            if (
                audit is None
                or audit.get("stage") != "authoring_numeric"
                or audit.get("proposal_scope") not in {"numbers", "all"}
                or audit.get("target_constellation_id") is not None
                or audit.get("attempt_state") != "COMPLETED"
                or (audit.get("outcome") != "SUCCEEDED" and audit.get('numeric_validation_passed') is not True)
                or audit.get('numeric_validation_passed') is False
                or audit.get("proposal_rejected") is True
                or audit.get("proposal_resolved") is True
                or audit.get("proposal_applied") is True
                or not isinstance(audit.get("proposal_payload"), Mapping)
            ):
                raise _conflict_error("数值提案已失效或已处理；草稿没有更新。")
            if audit.get("expected_revision") != record.revision - 1:
                raise _conflict_error("数值提案绑定的草稿修订已变化；提案没有应用。")
            proposal_payload = copy.deepcopy(dict(audit["proposal_payload"]))
            original_proposal = CombatAuthoringNumericIRV1.model_validate(proposal_payload)
            current_catalog = build_authoring_numeric_catalog(CombatAuthoringDraftV1.model_validate(payload), audits)
            if audit.get("numeric_target_catalog_digest") and audit["numeric_target_catalog_digest"] != current_catalog.digest:
                raise _conflict_error("数值提案的机制目标目录已变化；草稿没有更新。")
            original_by_id = {item.authoring_id: item for item in original_proposal.values}
            accepted_ids = accepted_numeric_value_ids or []
            if not accepted_ids or len(accepted_ids) != len(set(accepted_ids)) or any(item not in original_by_id for item in accepted_ids):
                raise _conflict_error("接受的数值参数不属于当前提案；草稿没有更新。")
            draft_numeric = payload.get("numeric") if isinstance(payload, Mapping) else None
            draft_values = draft_numeric.get("values", []) if isinstance(draft_numeric, Mapping) else []
            draft_by_id = {
                item.get("authoring_id"): item
                for item in draft_values
                if isinstance(item, Mapping) and isinstance(item.get("authoring_id"), str)
            }
            accepted_values = []
            for authoring_id in accepted_ids:
                saved = draft_by_id.get(authoring_id)
                if not isinstance(saved, Mapping):
                    raise _conflict_error("接受的数值没有写入草稿；提案状态未改变。")
                original = original_by_id[authoring_id]
                before = audit.get("proposal_before_payload")
                before_entries = before.get("values", []) if isinstance(before, Mapping) else []
                legacy_unbound = saved.get("target_id") is None and any(
                    isinstance(entry, Mapping) and entry.get("authoring_id") == authoring_id and entry.get("target_id") is None
                    for entry in before_entries
                )
                if (saved.get("target_id") != original.target_id and not legacy_unbound) or saved.get("unit") != original.unit or (original.target_fingerprint and saved.get("target_fingerprint") != original.target_fingerprint):
                    raise _conflict_error("数值提案的机制引用或单位被更改；草稿没有更新。")
                accepted_values.append(copy.deepcopy(dict(saved)))
            proposal_payload["values"] = accepted_values
            proposal_payload["constellations"] = []
            proposal_payload["rotations"] = []
            audit["proposal_payload"] = proposal_payload
            audit["proposal_applied"] = True
            audit["proposal_resolved"] = True
            audit["proposal_resolution"] = "USER_ACCEPTED_NUMERIC_VALUES"
            audit["accepted_numeric_value_ids"] = list(accepted_ids)
            audit["applied_draft_revision"] = record.revision
            audit["proposal_applied_at"] = datetime.now(timezone.utc).isoformat()
            changed = True

        for audit in reversed(audits):
            if not isinstance(audit, dict) or audit.get("proposal_applied") or audit.get("proposal_rejected"):
                continue
            if audit.get("attempt_state") != "COMPLETED" or audit.get("outcome") != "SUCCEEDED":
                continue
            if audit.get("stage") == "authoring_skill":
                skill = skills.get(audit.get("target_slot"))
                if not _authoring_skill_is_complete(skill):
                    continue
                proposed_skill = audit.get("proposal_payload")
                if isinstance(proposed_skill, Mapping) and any(
                    proposed_skill.get(field) != skill.get(field)
                    for field in ("name", "description", "trigger", "actions", "required_numeric_fields")
                ):
                    continue
                audit["proposal_applied"] = True
                audit["applied_draft_revision"] = record.revision
                audit["proposal_applied_at"] = datetime.now(timezone.utc).isoformat()
                changed = True
            elif audit.get("stage") == "authoring_numeric":
                if not _authoring_numeric_proposal_is_applied(audit, payload):
                    continue
                audit["proposal_applied"] = True
                audit["applied_draft_revision"] = record.revision
                audit["proposal_applied_at"] = datetime.now(timezone.utc).isoformat()
                changed = True

        if changed:
            unit.combat_skillkit_generation_runs.update(
                run_id,
                expected_revision=run.revision,
                audits=audits,
            )

    def review_authoring_mechanic_decision(self, run_id: str, attempt_id: str, decision_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Review one amendment inside the retained numeric proposal's existing audit.

        Applying a decision and its free numeric revalidation is one transaction.
        Rejection/editing never changes the work; no path invokes a Provider.
        """
        action = payload.get('action')
        if action not in {'APPLY', 'REJECT', 'EDIT', 'RESET'} or decision_id not in {f'{i}A' for i in range(1, 7)}:
            raise _request_error('机制审核操作不正确。')
        review = self.get_ai_generation_run(run_id).get('authoring_numeric_proposal')
        draft_record = self.get_authoring_draft(run_id)
        if not review or review['attempt_id'] != attempt_id or not draft_record:
            raise _conflict_error('原数值提案不存在或已处理；没有修改草稿。')
        numeric = CombatAuthoringNumericIRV1.model_validate(review['numeric'])
        with PersistenceUnitOfWork(self.database_path) as unit:
            run = _get_generation_run(unit, run_id)
            current = unit.combat_skillkit_drafts.get(draft_record['draft_id'])
            audits = copy.deepcopy(run.audits)
            audit = next(item for item in audits if item.get('attempt_id') == attempt_id)
            decisions = audit.setdefault('mechanic_decisions', {})
            previous = decisions.get(decision_id, {})
            terminal = previous.get('status') in {'APPLIED', 'REJECTED'}
            if terminal:
                if (action == 'APPLY' and previous['status'] == 'APPLIED') or (action == 'REJECT' and previous['status'] == 'REJECTED'):
                    return {'draft': draft_record, 'generation_run': self.get_ai_generation_run(run_id), 'idempotent': True}
                raise _conflict_error('这项机制建议已处理；请使用原编辑入口发起新的修改。')
            if isinstance(payload.get('expected_revision'), bool) or payload.get('expected_revision') != current.revision:
                raise _conflict_error('草稿修订已变化；原建议和手动修改保留，请重新读取。')
            before = CombatAuthoringDraftV1.model_validate(current.payload)
            candidates = build_decision_candidates(before, numeric, decisions)
            candidate = next((item for item in candidates if item['id'] == decision_id), None)
            if candidate is None:
                raise _conflict_error('当前机制或数值证据不足，不能套用该推荐方案。')
            if action != 'REJECT' and payload.get('source_fingerprint') != candidate['source_fingerprint']:
                raise _conflict_error('推荐方案来源已变化；请查看最新对比后再操作。')
            if candidate.get('conflict') and action not in {'REJECT', 'RESET'}:
                raise _conflict_error('这项手动修改基于旧内容；请保留或复制后按最新草稿刷新建议。')
            audit.setdefault('numeric_original_payload', copy.deepcopy(audit.get('proposal_payload') or review['numeric']))
            if action in {'EDIT', 'RESET'}:
                edits = payload.get('edits', {})
                if not isinstance(edits, Mapping):
                    raise _request_error('手动修改内容不正确。')
                candidate['edit_history'] = [*previous.get('edit_history', []), copy.deepcopy(previous.get('edits', {}))]
                if action == 'EDIT':
                    try:
                        candidate = revise_decision(candidate, dict(edits))
                    except ValueError as error:
                        raise _request_error(str(error)) from None
                else:
                    candidate['edits'] = {}
                decisions[decision_id] = candidate
            elif action == 'REJECT':
                decisions[decision_id] = {**candidate, 'status': 'REJECTED', 'reviewed_at': datetime.now(timezone.utc).isoformat()}
            else:
                if payload.get('edits') is not None:
                    if not isinstance(payload['edits'], dict):
                        raise _request_error('手动修改内容不正确。')
                    try:
                        candidate = revise_decision(candidate, payload['edits'])
                    except ValueError as error:
                        raise _request_error(str(error)) from None
                after = apply_decision(before, candidate)
                after.finalization = after.finalization.model_copy(update={'status': 'IN_PROGRESS'})
                accepted = {**candidate, 'status': 'APPLIED', 'applied_revision': current.revision + 1,
                            'reviewed_at': datetime.now(timezone.utc).isoformat(), 'rules': bind_accepted_sources(after, candidate)}
                after = _bind_reviewed_decision_to_typed_sources(before, after, candidate)
                accepted['rules'] = bind_accepted_sources(after, candidate)
                after.approved_mechanic_decisions = {
                    **before.approved_mechanic_decisions,
                    decision_id: copy.deepcopy(accepted),
                }
                decisions[decision_id] = accepted
                old_catalog = build_authoring_numeric_catalog(before, run.audits)
                new_catalog = build_authoring_numeric_catalog(after, audits)
                rule_by_parameter = {rule.get('parameter_id'): rule for rule in accepted['rules']}
                edited_paths = {'.'.join(map(str, item['path'])) for item in candidate['fields']}
                migrated = []
                migrations = []
                for entry in numeric.values:
                    rule = rule_by_parameter.get(entry.authoring_id)
                    old_target = old_catalog.targets.get(entry.target_id or '')
                    rebind = rule is not None or (old_target is not None and old_target['field_path'] in edited_paths)
                    proposed = entry
                    if rebind:
                        updates = {'target_fingerprint': None}
                        if rule and rule.get('target_id') and rule['kind'] != 'conditional_resource_gain':
                            updates['target_id'] = rule['target_id']
                        if rule and rule.get('per_resource') and entry.unit in {'percent_atk', '%ATK', '%atk', '%攻击力'}:
                            updates['unit'] = '%ATK/层'
                        if rule and rule['kind'] == 'window_multiplier':
                            updates.update(level_12=None, level_15=None, level_values=[])
                        proposed = entry.model_copy(update=updates)
                        rebound, errors = new_catalog.resolve(CombatAuthoringNumericIRV1(values=[proposed]))
                        if not errors:
                            proposed = rebound.values[0]
                        migrations.append({'parameter_id': entry.authoring_id, 'before_target': entry.target_id,
                                           'before_fingerprint': entry.target_fingerprint, 'after_target': proposed.target_id,
                                           'after_fingerprint': proposed.target_fingerprint, 'before_unit': entry.unit, 'after_unit': proposed.unit})
                    migrated.append(proposed)
                numeric = numeric.model_copy(update={'values': migrated})
                bound, issues, catalog = _numeric_review_validation(after, numeric, audits)
                audit.setdefault('numeric_validation_history', []).append({'decision_id': decision_id, 'revision': current.revision + 1,
                    'numeric': bound.model_dump(mode='json'), 'binding_migrations': migrations, 'issues': issues, 'provider_call_count': 0})
                for rule in accepted['rules']:
                    if rule['kind'] == 'not_applicable_fixed_cost':
                        audit.setdefault('numeric_entry_dispositions', {})[rule['parameter_id']] = {'status': 'NOT_APPLICABLE', 'reason': rule['reason'], 'decision_id': decision_id}
                audit.update(proposal_payload=bound.model_dump(mode='json'), expected_revision=current.revision + 1,
                             numeric_validation_passed=not issues, validation_issues=issues, numeric_target_catalog_digest=catalog.digest)
                unit.combat_skillkit_drafts.update(current.draft_id, current.revision, payload=after.model_dump(mode='json'), source_fingerprint=current.source_fingerprint)
                if decision_id == '1A':
                    core = copy.deepcopy(run.core_proposal)
                    approved_resource = after.core_concept['resources'][0]
                    source = next((resource for resource in (core or {}).get('resources', []) if resource.get('resource_id') == approved_resource['resource_id']), None)
                    if source is None:
                        raise _conflict_error('Stage A 中未找到对应资源；没有修改草稿或授权。')
                    source['gained_by_slots'] = list(approved_resource['gained_by_slots'])
                    unit.combat_skillkit_generation_runs.update(run_id, expected_revision=run.revision, audits=audits, core_proposal=core)
                else:
                    unit.combat_skillkit_generation_runs.update(run_id, expected_revision=run.revision, audits=audits)
            if action != 'APPLY':
                unit.combat_skillkit_generation_runs.update(run_id, expected_revision=run.revision, audits=audits)
        return {'draft': self.get_authoring_draft(run_id), 'generation_run': self.get_ai_generation_run(run_id), 'provider_call_count': 0}

    def validate_authoring_numeric_proposal(self, run_id: str, attempt_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Persist a user's reviewed numeric corrections without calling a Provider.

        Preserve the original encrypted response and failed outcome. A separate
        validation result permits acceptance only after the entire contract passes.
        ``save_as_draft`` keeps the selected values in this linked proposal audit,
        so unfinished values remain recoverable without masquerading as accepted
        Authoring Draft numbers or being reinterpreted as their own targets.
        """
        save_as_draft = payload.get('save_as_draft', False)
        if not isinstance(save_as_draft, bool):
            raise _request_error('save_as_draft 必须是布尔值。')
        selected_value_ids = payload.get('selected_value_ids')
        if save_as_draft:
            if (
                not isinstance(selected_value_ids, list)
                or len(selected_value_ids) > 80
                or any(not isinstance(item, str) or not re.fullmatch(r'[a-z][a-z0-9_]{1,79}', item) for item in selected_value_ids)
                or len(selected_value_ids) != len(set(selected_value_ids))
            ):
                raise _request_error('待完善数值草稿的参数选择不正确。')
        elif selected_value_ids is not None:
            raise _request_error('只有保存待完善数值草稿时才能提交参数选择。')

        draft = self.get_authoring_draft(run_id)
        review = self.get_ai_generation_run(run_id).get('authoring_numeric_proposal')
        if not draft or not review or review.get('attempt_id') != attempt_id or review.get('proposal_scope') != 'numbers':
            raise _conflict_error('数值提案不存在或已处理；原草稿保持不变。')
        if payload.get('expected_revision') != draft['revision']:
            raise _conflict_error('草稿已变化；请重新读取后验证，当前编辑内容仍保留。')
        try:
            numeric = CombatAuthoringNumericIRV1.model_validate(payload.get('numeric'))
        except ValidationError:
            raise _request_error('数值条目的结构不正确；提案和草稿均未改变。') from None
        original_ids = [entry['authoring_id'] for entry in review['numeric']['values']]
        ids = [entry.authoring_id for entry in numeric.values]
        if len(ids) != len(set(ids)) or set(ids) != set(original_ids) or numeric.constellations or numeric.rotations:
            raise _conflict_error('重新验证必须保留完整参数集；不能丢弃错误条目或修改命座机制。')
        if save_as_draft:
            dispositions = review.get('numeric_entry_dispositions', {})
            eligible_ids = set(original_ids) - (set(dispositions) if isinstance(dispositions, Mapping) else set())
            if not set(selected_value_ids).issubset(eligible_ids):
                raise _conflict_error('待完善数值草稿包含不适用或不存在的参数；原提案保持不变。')
        with PersistenceUnitOfWork(self.database_path) as unit:
            current = _get_generation_run(unit, run_id)
            stored = unit.combat_skillkit_drafts.get(draft['draft_id'])
            if stored.revision != draft['revision']:
                raise _conflict_error('草稿已变化；提案未更新。')
            audit = next(item for item in current.audits if item.get('attempt_id') == attempt_id)
            if any(audit.get(flag) for flag in ('proposal_applied', 'proposal_resolved', 'proposal_rejected', 'proposal_superseded')):
                raise _conflict_error('提案已处理；没有重复写入。')
            if audit.get("repair_target_id"):
                bound, issues, catalog = _numeric_target_repair_validation(
                    CombatAuthoringDraftV1.model_validate(stored.payload),
                    numeric,
                    current.audits,
                    audit["repair_target_id"],
                )
            else:
                bound, issues, catalog = _numeric_review_validation(
                    CombatAuthoringDraftV1.model_validate(stored.payload), numeric, current.audits,
                )
            audits = copy.deepcopy(current.audits)
            audit = next(item for item in audits if item.get('attempt_id') == attempt_id)
            audit.setdefault('numeric_validation_history', []).append({'revision': stored.revision, 'numeric': numeric.model_dump(mode='json'), 'issues': issues, 'at': datetime.now(timezone.utc).isoformat()})
            audit.setdefault('proposal_original_revision', audit.get('expected_revision'))
            audit.update({'proposal_payload': bound.model_dump(mode='json'), 'validation_issues': issues, 'numeric_validation_passed': not issues,
                          'expected_revision': stored.revision, 'numeric_target_catalog_digest': catalog.digest})
            if save_as_draft:
                audit.update({
                    'numeric_draft_saved': True,
                    'numeric_draft_saved_value_ids': list(selected_value_ids),
                    'numeric_draft_saved_at': datetime.now(timezone.utc).isoformat(),
                })
            unit.combat_skillkit_generation_runs.update(run_id, expected_revision=current.revision, audits=audits)
        return self.get_ai_generation_run(run_id)['authoring_numeric_proposal']

    def reject_authoring_proposal(self, run_id: str, attempt_id: str) -> dict[str, Any]:
        """Persist a user's rejection so refresh does not resurrect that proposal."""

        if not isinstance(attempt_id, str) or not re.fullmatch(r"[a-f0-9]{32}", attempt_id):
            raise _request_error("提案标识不正确。")
        found = False
        with PersistenceUnitOfWork(self.database_path) as unit:
            run = _get_generation_run(unit, run_id)
            audits = copy.deepcopy(run.audits)
            for audit in audits:
                if not isinstance(audit, dict) or audit.get("attempt_id") != attempt_id:
                    continue
                found = True
                if audit.get("stage") not in {"authoring_skill", "authoring_numeric", "authoring_name"}:
                    raise _conflict_error("该任务记录不是可审核的创作提案。")
                if audit.get("proposal_rejected") is True:
                    break
                if audit.get("proposal_applied") is True or audit.get("proposal_resolved") is True:
                    raise _conflict_error("已处理完成的提案不能再拒绝。")
                if (
                    audit.get("attempt_state") != "COMPLETED"
                    or (audit.get("outcome") != "SUCCEEDED" and not (audit.get('stage') == 'authoring_numeric' and audit.get('proposal_scope') == 'numbers'))
                    or (not isinstance(audit.get("proposal_payload"), Mapping) and not (audit.get('stage') == 'authoring_numeric' and audit.get('outcome') == 'FAILED' and audit.get('diagnostic_artifact_id')))
                ):
                    raise _conflict_error("该提案当前不可拒绝。")
                audit["proposal_rejected"] = True
                audit["rejected_at"] = datetime.now(timezone.utc).isoformat()
                if audit.get("stage") == "authoring_name":
                    proposal = audit.get("proposal_payload", {})
                    if proposal.get("target_type") in {"constellation", "constellation_group"}:
                        for item in proposal.get("items", []):
                            if not isinstance(item, Mapping):
                                continue
                            target_id = item.get("target_id")
                            if not isinstance(target_id, str):
                                continue
                            source_attempt_id, original_name, _ = _constellation_name_review_snapshot(
                                audit, target_id
                            )
                            candidates = item.get("candidates", [])
                            _sync_rejected_constellation_name_reviews(
                                audits,
                                target_id=target_id,
                                source_attempt_id=source_attempt_id,
                                before_name=original_name,
                                rejected_names=[
                                    candidate.get("name")
                                    for candidate in candidates
                                    if isinstance(candidate, Mapping)
                                    and isinstance(candidate.get("name"), str)
                                ],
                                rejected_attempt_id=attempt_id,
                            )
                unit.combat_skillkit_generation_runs.update(
                    run_id,
                    expected_revision=run.revision,
                    audits=audits,
                )
                break
        if not found:
            raise WebApplicationError(
                "COMBAT_AUTHORING_PROPOSAL_NOT_FOUND",
                "没有找到这项待审核提案。",
                status_code=404,
                stage="authoring_proposal",
                retryable=False,
            )
        return self.get_ai_generation_run(run_id)

    def propose_authoring_name(self, run_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Persist one names-only Provider proposal without modifying the authoring draft."""

        run = self._load_generation_run(run_id)
        snapshot = self.get_authoring_draft(run_id)
        target_type = payload.get("target_type")
        target_id = payload.get("target_id")
        source_constellation_proposal_attempt_id = payload.get(
            "source_constellation_proposal_attempt_id"
        )
        expected_revision = payload.get("expected_revision")
        style_theme = payload.get("style_theme", "自由发挥")
        preference = payload.get("preference", "")
        replace_attempt_id = payload.get("replace_attempt_id")
        if replace_attempt_id is not None and (not isinstance(replace_attempt_id, str) or not re.fullmatch(r"[a-f0-9]{32}", replace_attempt_id)):
            raise _request_error("重新生成必须关联当前名称提案。")
        if snapshot is None:
            raise _request_error("创作草稿不存在，无法生成名称提案。")
        if target_type not in {"skill", "constellation", "skill_group", "constellation_group"}:
            raise _request_error("请选择技能、单个命座或整组技能/命座名称。")
        if isinstance(expected_revision, bool) or not isinstance(expected_revision, int):
            raise _request_error("expected_revision 必须是整数。")
        if expected_revision != snapshot["revision"]:
            raise _conflict_error("草稿已更新，请重新载入后再生成名称候选。")
        if not isinstance(style_theme, str) or len(style_theme) > 80:
            raise _request_error("命名风格需为不超过 80 字的文本。")
        if not isinstance(preference, str) or len(preference) > 500:
            raise _request_error("命名偏好需为不超过 500 字的文本。")

        authoring = CombatAuthoringDraftV1.model_validate(snapshot["draft"])
        pending_constellation_candidate = None
        validation_draft = authoring
        constellation_source_attempt_ids: dict[str, str | None] | None = None
        constellation_original_names: dict[str, str] = {}
        constellation_saved_names: dict[str, str] = {}
        unavailable_constellation_targets: dict[str, str] = {}
        if source_constellation_proposal_attempt_id is not None:
            if (
                target_type != "constellation"
                or not isinstance(source_constellation_proposal_attempt_id, str)
                or not re.fullmatch(r"[a-f0-9]{32}", source_constellation_proposal_attempt_id)
            ):
                raise _request_error("待审命座改名必须绑定一个有效的单项命座提案。")
            if not isinstance(target_id, str) or target_id not in {f"C{index}" for index in range(1, 7)}:
                raise _request_error("请选择 C1–C6 中的一个待审命座。")
            pending_constellation_candidate = _pending_constellation_proposal_candidate(
                run.audits, source_constellation_proposal_attempt_id, target_id
            )
            if pending_constellation_candidate is None:
                raise _conflict_error("待审命座不存在、已结束或该项已经处理；没有调用模型。")
            _, pending_numeric, pending_item = pending_constellation_candidate
            targets = [{
                "target_id": target_id,
                "name": pending_item.name,
                "effect": pending_item.effect,
            }]
            existing_numeric = authoring.numeric or CombatAuthoringNumericIRV1()
            constellations_by_id = {item.id: item for item in existing_numeric.constellations}
            constellations_by_id.update({item.id: item for item in pending_numeric.constellations})
            validation_draft = authoring.model_copy(update={
                "numeric": existing_numeric.model_copy(update={
                    "constellations": sorted(
                        constellations_by_id.values(),
                        key=lambda item: int(item.id[1:]),
                    ),
                }),
            })
        elif target_type == "constellation_group":
            if target_id is not None:
                raise _request_error("整组六命座命名不接受单个 target_id。")
            (
                targets,
                constellation_source_attempt_ids,
                constellation_original_names,
                constellation_saved_names,
                unavailable_constellation_targets,
            ) = _authoring_constellation_group_name_targets(authoring, run.audits, snapshot)
            if not targets:
                raise _request_error("当前没有包含机制说明的命座可供命名；请先补充命座效果。")
            numeric = authoring.numeric
            if numeric is None:
                stage_c = authoring.stage_c_proposal
                stage_items = stage_c.get("constellations", []) if isinstance(stage_c, Mapping) else []
                numeric = CombatAuthoringNumericIRV1.model_validate({
                    "schema_version": "combat_authoring_numeric_ir_v1",
                    "values": [],
                    "constellations": stage_items,
                    "rotations": [],
                })
            by_id = {item.id: item for item in numeric.constellations}
            for item_id, source_attempt_id in constellation_source_attempt_ids.items():
                if not source_attempt_id:
                    continue
                source = _pending_constellation_proposal_candidate(
                    run.audits,
                    source_attempt_id,
                    item_id,
                )
                if source is not None:
                    by_id[item_id] = source[2]
            validation_draft = authoring.model_copy(update={
                "numeric": numeric.model_copy(update={
                    "constellations": [by_id[key] for key in sorted(by_id)],
                }),
            })
        else:
            targets = _authoring_name_targets(authoring, target_type, target_id)
        original_names = {item["target_id"]: item.get("name", "") for item in targets}
        requested_intent = payload.get("naming_intent")
        try:
            naming_intent = NamingIntent(requested_intent if requested_intent is not None else (
                "REDESIGN" if any(original_names.values()) else "NEW"))
        except ValueError:
            raise _request_error("命名意图必须为 NEW、REDESIGN 或 POLISH；润色需由用户明确选择。") from None
        rejected_names = _rejected_authoring_names(run.audits, target_type, original_names)
        if target_type == "constellation":
            constellation_original_names = {item["target_id"]: item["name"] for item in targets}
        is_constellation_naming = target_type in {"constellation", "constellation_group"}
        max_name_calls = 1 if is_constellation_naming else 2
        # A coordinated group now requests 3–5 ideas per target, rather than
        # fitting six targets into the single-target output allowance.
        name_output_token_budget = max(2048, 768 * len(targets))
        name_focus = (
            "命座命名应对应该项实际强化效果或战术变化，选取角色一个真实可辨识的性格侧面；整组名称可以松散呼应，但每项须独立成立，不安排固定成长叙事。"
            if is_constellation_naming
            else "技能命名优先自然、好听、有记忆点，体现角色的语言风格与文化气质。技能效果是含义边界，不是必须逐字翻译的标题；名字不需要解释机制。"
        )
        creative_context = self._character_creative_context(
            run,
            task_goal=(
                "仅为指定命座名称提出候选；"
                if is_constellation_naming
                else "仅为指定技能名称提出候选；"
            ),
            user_supplement=f"命名风格：{style_theme}\n用户偏好：{preference}".strip(),
            draft_revision=snapshot["revision"],
            current_source=True,
        )
        context_trace = _creative_context_trace({"character_creative_context": creative_context})
        # A retry of the same pending request recovers its saved response. A
        # STARTING attempt blocks a second provider call while its result is unknown.
        with PersistenceUnitOfWork(self.database_path) as unit:
            current_run = _get_generation_run(unit, run_id)
            current_draft = unit.combat_skillkit_drafts.get(snapshot["draft_id"])
            if current_draft.revision != expected_revision:
                raise _conflict_error("草稿已更新，请重新载入后再生成名称候选。")
            existing = _pending_authoring_name_proposals(
                current_run.audits,
                {"revision": current_draft.revision, "draft": current_draft.payload},
            )
            if source_constellation_proposal_attempt_id is not None and _pending_constellation_proposal_candidate(
                current_run.audits,
                source_constellation_proposal_attempt_id,
                target_id,
            ) is None:
                raise _conflict_error("待审命座刚刚变化或已处理；没有调用模型。")
            for proposal in existing:
                if proposal["eligibility_status"] == "INVALIDATED":
                    continue
                audit = next((item for item in reversed(current_run.audits)
                              if isinstance(item, Mapping) and item.get("attempt_id") == proposal["attempt_id"]), None)
                if (
                    audit
                    and audit.get("target_type") == target_type
                    and audit.get("target_id") == target_id
                    and audit.get("source_constellation_proposal_attempt_id")
                    == source_constellation_proposal_attempt_id
                    and audit.get("style_theme") == style_theme
                    and audit.get("preference", "") == preference
                    and audit.get("naming_intent", "REDESIGN") == naming_intent.value
                    and (replace_attempt_id is None or audit.get("replaces_attempt_id") == replace_attempt_id)
                ):
                    return proposal
            if replace_attempt_id is not None and not any(
                item["attempt_id"] == replace_attempt_id and item["target_type"] == target_type
                and item["target_id"] == target_id
                and item.get("source_constellation_proposal_attempt_id") == source_constellation_proposal_attempt_id
                for item in existing
            ):
                raise _conflict_error("要替换的名称提案已变化或已处理；没有调用模型。")
            if any(
                isinstance(item, Mapping)
                and item.get("stage") == "authoring_name"
                and item.get("attempt_state") == "STARTING"
                for item in current_run.audits
            ):
                raise _conflict_error("名称请求正在执行或调用结果未知，请先刷新任务记录。")

        provider = self._provider_configuration()
        model = self._build_model(provider)
        attempt_id = uuid4().hex
        with PersistenceUnitOfWork(self.database_path) as unit:
            current = _get_generation_run(unit, run_id)
            current_draft = unit.combat_skillkit_drafts.get(snapshot["draft_id"])
            if current_draft.revision != expected_revision:
                raise _conflict_error("草稿已更新，请重新载入后再生成名称候选。")
            recovered = _pending_authoring_name_proposals(
                current.audits,
                {"revision": current_draft.revision, "draft": current_draft.payload},
            )
            if source_constellation_proposal_attempt_id is not None and _pending_constellation_proposal_candidate(
                current.audits,
                source_constellation_proposal_attempt_id,
                target_id,
            ) is None:
                raise _conflict_error("待审命座刚刚变化或已处理；没有调用模型。")
            for proposal in recovered:
                if proposal["eligibility_status"] == "INVALIDATED":
                    continue
                audit = next((item for item in reversed(current.audits)
                              if isinstance(item, Mapping) and item.get("attempt_id") == proposal["attempt_id"]), None)
                if (
                    audit
                    and audit.get("target_type") == target_type
                    and audit.get("target_id") == target_id
                    and audit.get("source_constellation_proposal_attempt_id")
                    == source_constellation_proposal_attempt_id
                    and audit.get("style_theme") == style_theme
                    and audit.get("preference", "") == preference
                    and audit.get("naming_intent", "REDESIGN") == naming_intent.value
                    and (replace_attempt_id is None or audit.get("replaces_attempt_id") == replace_attempt_id)
                ):
                    return proposal
            if replace_attempt_id is not None and not any(
                item["attempt_id"] == replace_attempt_id and item["target_type"] == target_type
                and item["target_id"] == target_id
                and item.get("source_constellation_proposal_attempt_id") == source_constellation_proposal_attempt_id
                for item in recovered
            ):
                raise _conflict_error("要替换的名称提案已变化或已处理；没有调用模型。")
            if any(
                isinstance(item, Mapping)
                and item.get("stage") == "authoring_name"
                and item.get("attempt_state") == "STARTING"
                for item in current.audits
            ):
                raise _conflict_error("名称请求正在执行或调用结果未知，请先刷新任务记录。")
            audits = copy.deepcopy(current.audits)
            audits.append({
                "stage": "authoring_name",
                "target_type": target_type,
                "target_id": target_id,
                "source_constellation_proposal_attempt_id": source_constellation_proposal_attempt_id,
                "target_ids": [item["target_id"] for item in targets],
                "expected_revision": expected_revision,
                "latest_applied_revision": expected_revision,
                "applied_names": {},
                "style_theme": style_theme,
                "preference": preference,
                "naming_intent": naming_intent.value,
                "replaces_attempt_id": replace_attempt_id,
                "original_names": original_names,
                "rejected_names": rejected_names,
                "attempt_id": attempt_id,
                "attempt_kind": "USER_NAME_PROPOSAL",
                "name_policy_version": (
                    _CONSTELLATION_NAME_POLICY_VERSION
                    if is_constellation_naming
                    else _SKILL_NAME_POLICY_VERSION
                ),
                "constellation_source_attempt_ids": copy.deepcopy(constellation_source_attempt_ids),
                "constellation_original_names": copy.deepcopy(constellation_original_names),
                "constellation_saved_names": copy.deepcopy(constellation_saved_names),
                "unavailable_constellation_targets": copy.deepcopy(unavailable_constellation_targets),
                "max_provider_calls": max_name_calls,
                "creative_context_trace": context_trace,
                "response_artifact_id": attempt_id if self.response_artifact_store is not None else None,
                "attempt_state": "STARTING",
                "provider_call_status": "UNKNOWN",
                "outcome": "UNKNOWN",
            })
            unit.combat_skillkit_generation_runs.update(run_id, expected_revision=current.revision, audits=audits)

        identity = authoring.combat_identity
        context = {
            "character_creative_context": creative_context,
            "character_name": authoring.character_name,
            "character_role": identity,
            "core_concept": authoring.core_concept,
            "resource_concepts": authoring.core_concept.get("resources", []) if isinstance(authoring.core_concept, Mapping) else [],
            "naming_style": style_theme,
            "user_preference": preference,
            "target_type": target_type,
            "target_id": target_id,
            "source_constellation_proposal_attempt_id": source_constellation_proposal_attempt_id,
            "target_content": targets,
            "existing_skill_names": {slot: skill.name for slot, skill in authoring.skills.items()},
            "existing_constellation_names": ({
                **constellation_original_names,
                **constellation_saved_names,
            } if target_type == "constellation_group" else {
                item.id: item.name
                for item in (validation_draft.numeric.constellations if validation_draft.numeric else [])
            }),
            "constellation_saved_names": constellation_saved_names,
            "unavailable_constellation_targets": unavailable_constellation_targets,
            "instructions": (
                "只生成名称候选。每个目标优先返回 3–5 个有效选项；部分候选不确定时保留其余有效项，不用占位名补足，也不因此自动重试。"
                + ("只命名 target_content 中列出的命座；待审候选优先于已保存值，saved_name 仅作风格参考。未列出的命座没有足够机制资料，禁止猜测或补写。" if target_type == "constellation_group" else "")
                + "命座名称重设计只改变 name；effect、数值、引用及 C3 固定 progression 全部保持原样。"
                + "先阅读 character_creative_context 中实际提供的人物性格、行为习惯、兴趣、关系、语言与幽默方式、情感反差和战斗定位；本机指南若有内容只作非 Canon 创作参考。"
                "只使用资料中确实存在的特点，缺失处不补造。把人物特点转成命名语气、语言节奏、意象、幽默程度或文化词源选择，不直接复述背景，也不要求每个名字塞入角色关键词。"
                "用语言气质、意象和语感体现角色，而非逐项对应人物词与机制词。自检：若换成性格明显不同的角色依然毫无违和，可检查语气是否太通用；这不是要求把性格词写进名称。"
                "候选之间应在意象、措辞或气质上有真实差异，不是同义替换；避免属性词加动作词的拼接、重复同一意象、机械四字结构、生僻字堆叠和默认宏大终局词，除非它确实来自该角色。"
                "名称要好读、好记、有辨识度，适合二次元游戏；长度和语言依角色选择，不强制姓氏、四字词、中文或典故，不照搬其他游戏名称。"
                "输出字段严格分工：name 只放可直接展示的候选名，不放解释、技能描述或数值；style 用短语概括风格；theme_association 简述人物气质依据；rationale 用一两句解释语言、意象、音韵或幽默的选择，不把机制摘要当成审美依据。"
                "若某些候选不确定，保留有效候选，不要用占位名称凑数。"
                "不要返回或修改技能效果、动作、数值、参数 ID、触发条件、命座效果或战斗机制。"
                "允许中文、外语或混合命名；相近但不同的名称可供用户评价，不要因轻微相似而硬性拒绝。"
                + (_CONSTELLATION_NAME_HARD_INSTRUCTION if is_constellation_naming else "")
                + name_focus
            ),
        }
        context["naming_intent"] = naming_intent.value
        context["naming_contract"] = naming_generation_guidance(naming_intent)
        context["polish_reference_names" if naming_intent == NamingIntent.POLISH else "comparison_only_not_style_examples"] = original_names
        context["user_rejected_names"] = {key: values[-30:] for key, values in rejected_names.items()}
        context["omitted_rejection_counts"] = {key: max(0, len(values) - 30) for key, values in rejected_names.items()}
        context["previous_manual_candidate_choices"] = _manual_authoring_name_choices(run.audits, target_type, original_names)
        # Keep effects intact, but do not repeat the target names as positive
        # creative examples. The immutable snapshot remains in the review audit.
        context["target_content"] = [{key: value for key, value in item.items() if key not in {"name", "saved_name"}} for item in targets]
        for collection in ("existing_skill_names", "existing_constellation_names", "constellation_saved_names"):
            context[collection] = {key: value for key, value in context[collection].items() if key not in original_names}
        if not is_constellation_naming:
            context["naming_quality"] = {
                "priority": "自然语感、音韵和记忆点优先，其次是角色气质与整组协调；不是关键词覆盖率。",
                "context_use": "阅读当前正式人物档案、已确认武器、可用世界观和目标效果。将其转化为语言气质，不照抄武器名、技能槽或内部机制字段。现有名称供排重与协调，旧名称的词根不必保留。",
                "hard_negative": _SKILL_NAME_HARD_INSTRUCTION,
                "policy_version": _SKILL_NAME_POLICY_VERSION,
                "avoid_defaults": "禁止分隔拼接式技能名；同时避免性格词+武器词、动作词+机制词或另一种固定四字模板。",
                "creative_diversity": "先构思不同的命名理由，再写名称。可从日常说法、意象、典故、幽默、外语等方向自主选择，不要求固定配额；候选不能只是近义替换、词序调整或同一关键词重排。",
                "return_order": "按自然语感、音韵、意象辨识度和角色契合自检，较成熟的候选排前；机制关键词出现多少不加分，不输出伪精确评分。",
                "group_review": "返回前通读候选与整组已有技能名，检查语言是否自然、读音是否顺口、各自意象是否独立，避免同一个核心词反复出现。重复结构或词根应优先重新构思，但不要只删分隔符。",
                "form_freedom": "允许单字、双字、三字、四字及更长的自然名称，也允许符合角色的外文；不要为凑字数或统一格式改坏名字。不照搬其他游戏名，不新增 Canon 事实。",
            }
        prompt = AgentPrompt(
            system_contract=(
                f"只输出 {COMBAT_AUTHORING_NAME_IR_V1} 严格 JSON。仅为指定目标提供名称候选；禁止提出任何设计字段变更。"
                + (_CONSTELLATION_NAME_HARD_INSTRUCTION if is_constellation_naming else _SKILL_NAME_HARD_INSTRUCTION)
                + naming_generation_guidance(naming_intent)
            ),
            character=_combat_designer_character_view(run.character_id, run.base_kit["display_name"]),
            runtime=_combat_designer_runtime_view(),
            messages=(ConversationMessage("user", "请依据当前作品上下文，独立生成可供用户选择的命名候选。"),),
            available_tools=(),
            session_id=f"combat-designer-{run.run_id}-names-{attempt_id}",
            turn_number=1,
            response_format=COMBAT_AUTHORING_NAME_IR_V1,
            invocation_purpose="combat_skillkit_authoring_name",
            max_output_tokens=name_output_token_budget,
            authoring_payload=context,
        )
        turn = None
        response_artifact_status = "UNAVAILABLE"
        response_artifact_id = attempt_id
        provider_calls_started = 0
        name_call_audits: list[dict[str, Any]] = []
        hard_errors: list[dict[str, str]] = []
        try:
            with default_invocation_context(budget_seconds=90.0):
                for call_index in range(max_name_calls):
                    turn = None
                    provider_calls_started += 1
                    turn = model.generate(prompt)
                    response_artifact_status = self._save_authoring_name_response(run, response_artifact_id, turn)
                    call_audit = _stage_invocation_audit(
                        "authoring_name", turn.invocation, provider=provider.route.provider_id,
                        model=provider.route.model_id, response_contract=COMBAT_AUTHORING_NAME_IR_V1,
                        output_token_budget=name_output_token_budget, outcome="SUCCEEDED",
                    )
                    name_call_audits.append(call_audit)
                    rejected: list[dict[str, str]] = []
                    try:
                        proposal, validation_warnings = _sanitize_authoring_name_proposal(
                            turn.structured_output, target_type=target_type, target_id=target_id,
                            expected_targets=targets, draft=validation_draft, hard_errors=rejected,
                            enforce_constellation_name_policy=is_constellation_naming,
                            naming_intent=naming_intent,
                            original_names=original_names,
                            rejected_names=rejected_names,
                        )
                    except _SkillNameHardNegativeError as hard_error:
                        hard_errors.extend(hard_error.issues)
                        call_audit.update(outcome="FAILED", validation_result="HARD_ERROR")
                        if call_index + 1 >= max_name_calls:
                            raise
                        # Persist the one retry reservation BEFORE calling. A
                        # restart cannot repeat an uncertain charge or recover
                        # the rejected initial artifact as a successful result.
                        retry_artifact_id = uuid4().hex
                        self._reserve_authoring_name_regeneration(
                            run_id, attempt_id, retry_artifact_id, name_call_audits, hard_errors,
                        )
                        response_artifact_id = retry_artifact_id
                        response_artifact_status = "UNAVAILABLE"
                        prompt = replace(
                            prompt,
                            authoring_payload={**context, "hard_negative_regeneration": {
                                "severity": "HARD_ERROR",
                                "field_errors": hard_error.issues,
                                "rejected_examples": hard_error.examples,
                                "instruction": naming_generation_guidance(naming_intent) + _SKILL_NAME_HARD_INSTRUCTION,
                                "scope": "只重新构思名称，保留原目标、角色上下文、机制和数值。此为唯一一次追加调用。",
                            }},
                            turn_number=2,
                            session_id=f"{prompt.session_id}-hard-negative-regeneration",
                        )
                        continue
                    hard_errors.extend(rejected)
                    call_audit["validation_result"] = "PASS"
                    break
        except Exception as error:
            hard_failure = isinstance(error, _SkillNameHardNegativeError)
            self._finish_authoring_skill_attempt(run_id, attempt_id, {
                "outcome": "FAILED",
                "provider_call_status": "RESPONSE_RECEIVED" if turn is not None else "UNKNOWN",
                "exception_type": type(error).__name__,
                "response_contract": COMBAT_AUTHORING_NAME_IR_V1,
                "response_artifact_status": response_artifact_status,
                "creative_context_trace": context_trace,
                "name_provider_attempts": name_call_audits,
                "provider_calls_started": provider_calls_started,
                "hard_errors": hard_errors,
                "regeneration_status": "FAILED" if provider_calls_started > 1 else "NOT_ATTEMPTED",
            })
            raise WebApplicationError(
                "COMBAT_AUTHORING_NAME_PROPOSAL_FAILED",
                (
                    "AI 命座名称违反命名硬禁止规则（HARD_ERROR），请展开字段诊断；当前作品未修改。"
                    if hard_failure and is_constellation_naming
                    else "AI 技能名称未通过命名硬规则（HARD_ERROR）；已用完一次重新生成机会，仍无合法候选。当前作品未修改。"
                    if hard_failure
                    else "名称候选校验或请求失败；当前作品未修改，系统不会继续自动重试。"
                ),
                status_code=422 if turn is not None else 502,
                stage="authoring_name",
                retryable=False,
                details={
                    "exception_type": type(error).__name__, "provider_call_status": "RESPONSE_RECEIVED" if turn is not None else "UNKNOWN",
                    "severity": "HARD_ERROR" if hard_failure else "ERROR", "field_errors": hard_errors,
                    "provider_calls_started": provider_calls_started, "max_provider_calls": max_name_calls,
                },
            ) from None

        audit = _stage_invocation_audit(
            "authoring_name", turn.invocation, provider=provider.route.provider_id,
            model=provider.route.model_id, response_contract=COMBAT_AUTHORING_NAME_IR_V1,
            output_token_budget=name_output_token_budget, outcome="SUCCEEDED",
        )
        audit["response_artifact_status"] = response_artifact_status
        if response_artifact_status == "AVAILABLE":
            audit["response_artifact_id"] = response_artifact_id
        audit.update({
            "target_type": target_type,
            "target_id": target_id,
            "target_ids": [item.target_id for item in proposal.items],
            "expected_revision": expected_revision,
            "latest_applied_revision": expected_revision,
            "applied_names": {},
            "kept_names": {},
            "constellation_source_attempt_ids": copy.deepcopy(constellation_source_attempt_ids),
            "constellation_original_names": copy.deepcopy(constellation_original_names),
            "unavailable_constellation_targets": copy.deepcopy(unavailable_constellation_targets),
            "proposal_payload": proposal.model_dump(mode="json"),
            "validation_warnings": validation_warnings,
            "style_theme": style_theme,
            "attempt_kind": "USER_NAME_PROPOSAL",
            "creative_context_trace": context_trace,
            "name_provider_attempts": name_call_audits,
            "provider_calls_started": provider_calls_started,
            "hard_errors": hard_errors,
            "regeneration_status": "SUCCEEDED" if provider_calls_started > 1 else "NOT_NEEDED",
        })
        self._finish_authoring_skill_attempt(run_id, attempt_id, audit)
        current = self.get_ai_generation_run(run_id)
        return next(item for item in current["authoring_name_proposals"] if item["attempt_id"] == attempt_id)

    def _reserve_authoring_name_regeneration(
        self, run_id: str, attempt_id: str, artifact_id: str,
        call_audits: list[dict[str, Any]], hard_errors: list[dict[str, str]],
    ) -> None:
        """Reserve exactly one hard-negative retry within the same name operation."""
        with PersistenceUnitOfWork(self.database_path) as unit:
            run = _get_generation_run(unit, run_id)
            audits = copy.deepcopy(run.audits)
            audit = next((item for item in audits if isinstance(item, dict) and item.get("attempt_id") == attempt_id), None)
            if audit is None or audit.get("attempt_state") != "STARTING" or audit.get("name_regeneration_reserved"):
                raise _conflict_error("命名重新生成机会已预留或已结束；不会重复调用模型。")
            audit.update({
                "name_regeneration_reserved": True,
                "name_provider_attempts": copy.deepcopy(call_audits),
                "hard_errors": copy.deepcopy(hard_errors),
                "provider_calls_started": 1,
                "response_artifact_id": artifact_id,
                "regeneration_status": "STARTING",
            })
            unit.combat_skillkit_generation_runs.update(run_id, expected_revision=run.revision, audits=audits)

    def _save_authoring_name_response(self, run: Any, attempt_id: str, turn: Any) -> str:
        """Keep the Provider response recoverable if the audit commit is interrupted."""

        if self.response_artifact_store is None:
            return "UNAVAILABLE"
        invocation = getattr(turn, "invocation", None)
        usage = _usage_summary(invocation) if invocation is not None else None
        structured_output = getattr(turn, "structured_output", None)
        raw_response = getattr(turn, "text", None)
        try:
            self.response_artifact_store.save(
                run_id=run.run_id,
                stage="skill_mechanics",
                response_contract=COMBAT_AUTHORING_NAME_IR_V1,
                structured_output=structured_output if isinstance(structured_output, Mapping) else None,
                raw_response=raw_response if isinstance(raw_response, str) else None,
                provider=getattr(invocation, "provider", None),
                model=getattr(invocation, "model", None),
                request_id=getattr(invocation, "provider_request_id", None),
                usage=usage,
                finish_reason=getattr(invocation, "finish_reason", None),
                artifact_id=attempt_id,
            )
        except StageResponseArtifactError:
            return "STORE_FAILED"
        return "AVAILABLE"

    def update_authoring_name_candidate(
        self,
        run_id: str,
        attempt_id: str,
        target_id: str,
        payload: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Edit a persisted name candidate without touching either design layer."""

        if not isinstance(attempt_id, str) or not re.fullmatch(r"[a-f0-9]{32}", attempt_id):
            raise _request_error("提案标识不正确。")
        if target_id not in {"basic_attack", "passive", "e", "q", "support", "r", *(f"C{index}" for index in range(1, 7))}:
            raise _request_error("命名目标必须为技能槽或 C1–C6。")
        candidate_index = payload.get("candidate_index")
        expected_revision = payload.get("expected_revision")
        name = payload.get("name")
        if isinstance(candidate_index, bool) or not isinstance(candidate_index, int) or candidate_index < 0:
            raise _request_error("名称候选序号不正确。")
        if isinstance(expected_revision, bool) or not isinstance(expected_revision, int):
            raise _request_error("expected_revision 必须是整数。")
        if not isinstance(name, str):
            raise _request_error("名称不能为空。")
        name = name.strip()
        if not name or len(name) > 80:
            raise _request_error("名称必须为 1–80 个字符。")
        try:
            with PersistenceUnitOfWork(self.database_path) as unit:
                run = _get_generation_run(unit, run_id)
                draft_record = next((record for record in unit.combat_skillkit_drafts.list()
                                     if record.schema_version == "combat_authoring_draft_v1"
                                     and record.payload.get("run_id") == run_id), None)
                if draft_record is None:
                    raise _request_error("创作草稿不存在，无法编辑命名候选。")
                if expected_revision != draft_record.revision:
                    raise _conflict_error("草稿已更新；请刷新后重新编辑名称候选。")
                audits = copy.deepcopy(run.audits)
                audit = next((item for item in audits if isinstance(item, dict) and item.get("attempt_id") == attempt_id), None)
                if (
                    audit is None
                    or audit.get("stage") != "authoring_name"
                    or audit.get("target_type") not in {"skill", "skill_group", "constellation", "constellation_group"}
                    or audit.get("proposal_rejected") is True
                    or audit.get("proposal_superseded") is True
                ):
                    raise _conflict_error("整组名称提案不存在或已结束。")
                if (
                    (audit.get("target_type") in {"skill", "skill_group"} or audit.get("name_policy_version") == _CONSTELLATION_NAME_POLICY_VERSION)
                    and _skill_name_uses_segment_joiner(name)
                ):
                    raise WebApplicationError(
                        "COMBAT_AUTHORING_NAME_HARD_ERROR",
                        "HARD_ERROR：命座名称禁止使用分隔符机械拼接。",
                        status_code=422,
                        stage="authoring_name",
                        retryable=False,
                        details={"severity": "HARD_ERROR", "rule_code": _SKILL_NAME_HARD_RULE},
                    )
                if audit.get("proposal_applied") is True:
                    raise _conflict_error("整组名称提案已全部处理。")
                _assert_audit_name_allowed(audit, target_id, name)
                proposal = CombatAuthoringNameIRV1.model_validate(audit.get("proposal_payload"))
                item_index = next((index for index, item in enumerate(proposal.items) if item.target_id == target_id), None)
                if item_index is None:
                    raise _request_error("该命座没有包含在本次名称提案中。")
                applied = audit.get("applied_names")
                kept = audit.get("kept_names")
                applied = applied if isinstance(applied, Mapping) else {}
                kept = kept if isinstance(kept, Mapping) else {}
                if target_id in applied or target_id in kept:
                    raise _conflict_error("该命座名称已处理，不能继续编辑此批候选。")
                source_attempt_ids = audit.get("constellation_source_attempt_ids")
                source_attempt_id = source_attempt_ids.get(target_id) if isinstance(source_attempt_ids, Mapping) else audit.get("source_constellation_proposal_attempt_id")
                if source_attempt_id is None:
                    latest_revision = audit.get("latest_applied_revision", audit.get("expected_revision"))
                    if draft_record.revision != latest_revision:
                        raise _conflict_error("草稿修订已变化；名称候选编辑已过期。")
                elif _pending_constellation_proposal_candidate(audits, source_attempt_id, target_id) is None:
                    raise _conflict_error("待审命座已变化或结束；名称候选编辑已过期。")
                if candidate_index >= len(proposal.items[item_index].candidates):
                    raise _request_error("该候选序号不属于此命座。")

                candidates = list(proposal.items[item_index].candidates)
                selected = candidates[candidate_index]
                try:
                    candidates[candidate_index] = CombatAuthoringNameCandidateV1.model_validate({
                        **selected.model_dump(mode="json"),
                        "name": name,
                    })
                except ValidationError:
                    raise _request_error("新名称不符合候选字段要求。") from None
                normalized_names = [_normalized_authoring_name(candidate.name) for candidate in candidates]
                if len(set(normalized_names)) != len(normalized_names):
                    raise _request_error("同一命座的名称候选不能重复。")
                items = list(proposal.items)
                items[item_index] = items[item_index].model_copy(update={"candidates": candidates})
                updated_proposal = CombatAuthoringNameIRV1.model_validate({
                    **proposal.model_dump(mode="json"),
                    "items": [item.model_dump(mode="json") for item in items],
                })
                audit["proposal_payload"] = updated_proposal.model_dump(mode="json")
                edits = audit.get("manual_name_edits")
                edits = list(edits) if isinstance(edits, list) else []
                edits.append({
                    "target_id": target_id,
                    "candidate_index": candidate_index,
                    "name": name,
                    "at": datetime.now(timezone.utc).isoformat(),
                })
                audit["manual_name_edits"] = edits
                unit.combat_skillkit_generation_runs.update(
                    run_id,
                    expected_revision=run.revision,
                    audits=audits,
                )
        except PersistenceWriteConflictError:
            raise _conflict_error("命名记录已被其他操作更新；请刷新后重试。") from None
        refreshed = self.get_ai_generation_run(run_id)
        return next(item for item in refreshed["authoring_name_proposals"] if item["attempt_id"] == attempt_id)

    def apply_authoring_name_proposal(self, run_id: str, attempt_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Apply exactly one selected display name and atomically persist its audit."""

        if isinstance(payload.get("selections"), list):
            return self._apply_authoring_name_proposal_selections(run_id, attempt_id, payload)

        if not isinstance(attempt_id, str) or not re.fullmatch(r"[a-f0-9]{32}", attempt_id):
            raise _request_error("提案标识不正确。")
        target_id = payload.get("target_id")
        candidate_index = payload.get("candidate_index")
        expected_revision = payload.get("expected_revision")
        if isinstance(target_id, str) and target_id in {f"C{index}" for index in range(1, 7)}:
            run = self._load_generation_run(run_id)
            source_audit = next((item for item in run.audits
                                 if isinstance(item, Mapping) and item.get("attempt_id") == attempt_id), None)
            source_proposal = source_audit.get("proposal_payload") if isinstance(source_audit, Mapping) else None
            if isinstance(source_proposal, Mapping) and source_proposal.get("target_type") == "constellation_group":
                return self._apply_authoring_name_proposal_selections(run_id, attempt_id, {
                    "expected_revision": expected_revision,
                    "selections": [{
                        "target_id": target_id,
                        "candidate_index": candidate_index,
                        "decision": "APPLY",
                    }],
                })
        if not isinstance(target_id, str) or isinstance(candidate_index, bool) or not isinstance(candidate_index, int) or candidate_index < 0:
            raise _request_error("名称提案的目标或候选序号不正确。")
        if isinstance(expected_revision, bool) or not isinstance(expected_revision, int):
            raise _request_error("expected_revision 必须是整数。")
        try:
            with PersistenceUnitOfWork(self.database_path) as unit:
                run = _get_generation_run(unit, run_id)
                draft_record = next((record for record in unit.combat_skillkit_drafts.list()
                                     if record.schema_version == "combat_authoring_draft_v1"
                                     and record.payload.get("run_id") == run_id), None)
                if draft_record is None:
                    raise _request_error("创作草稿不存在，无法应用名称。")
                audits = copy.deepcopy(run.audits)
                audit = next((item for item in audits if isinstance(item, dict) and item.get("attempt_id") == attempt_id), None)
                if audit is None or audit.get("stage") != "authoring_name":
                    raise WebApplicationError("COMBAT_AUTHORING_PROPOSAL_NOT_FOUND", "没有找到这项待审核名称提案。", status_code=404, stage="authoring_name", retryable=False)
                if audit.get("proposal_rejected") is True:
                    raise _conflict_error("此名称提案已被拒绝。")
                if audit.get("proposal_superseded") is True:
                    raise _conflict_error("此命名提案已被新提案替代；历史记录仍保留。")
                applied_names = audit.get("applied_names")
                applied_names = dict(applied_names) if isinstance(applied_names, Mapping) else {}
                if target_id in applied_names:
                    raise _conflict_error("该目标名称已经应用；请选择尚未处理的目标。")
                proposal = CombatAuthoringNameIRV1.model_validate(audit.get("proposal_payload"))
                item = next((item for item in proposal.items if item.target_id == target_id), None)
                if item is None or candidate_index >= len(item.candidates):
                    raise _request_error("所选目标或候选不属于这项提案。")
                selected = item.candidates[candidate_index]
                _assert_audit_name_allowed(audit, target_id, selected.name)
                # Eligibility is evaluated now, independently of the policy
                # version that originally generated or cached the proposal.
                blocked_name_policy = (
                    proposal.target_type in {"skill", "skill_group"}
                    or (
                        proposal.target_type in {"constellation", "constellation_group"}
                        and audit.get("name_policy_version") == _CONSTELLATION_NAME_POLICY_VERSION
                    )
                )
                if blocked_name_policy and _skill_name_uses_segment_joiner(selected.name):
                    raise WebApplicationError(
                        "COMBAT_AUTHORING_NAME_HARD_ERROR", "HARD_ERROR：此命名候选已按当前规则失效，不能应用或保存。",
                        status_code=422, stage="authoring_name", retryable=False,
                        details={"severity": "HARD_ERROR", "rule_code": _SKILL_NAME_HARD_RULE},
                    )
                source_constellation_attempt_id = audit.get(
                    "source_constellation_proposal_attempt_id"
                )
                before_name = _authoring_name_from_payload(draft_record.payload, target_id)
                if source_constellation_attempt_id is not None:
                    if (
                        proposal.target_type != "constellation"
                        or expected_revision != draft_record.revision
                    ):
                        raise _conflict_error("草稿已变化或命名目标不匹配；待审命座没有修改。")
                    parent_candidate = _pending_constellation_proposal_candidate(
                        audits, source_constellation_attempt_id, target_id
                    )
                    if parent_candidate is None:
                        raise _conflict_error("待审命座已处理或过期；名称没有写入草稿。")
                    parent_audit, parent_numeric, parent_item = parent_candidate
                    before_name = parent_item.name
                    updated_item = parent_item.model_copy(update={"name": selected.name})
                    updated_numeric = parent_numeric.model_copy(update={
                        "constellations": [
                            updated_item if item.id == target_id else item
                            for item in parent_numeric.constellations
                        ],
                    })
                    parent_audit["proposal_payload"] = updated_numeric.model_dump(mode="json")
                    edits = parent_audit.get("constellation_edits")
                    edits = list(edits) if isinstance(edits, list) else []
                    edits.append({
                        "target_id": target_id,
                        "before": parent_item.model_dump(mode="json"),
                        "after": updated_item.model_dump(mode="json"),
                        "edited_fields": ["name"],
                        "source": "ai_name_proposal",
                        "at": datetime.now(timezone.utc).isoformat(),
                    })
                    parent_audit["constellation_edits"] = edits
                    applied_names[target_id] = selected.name
                    audit["applied_names"] = applied_names
                    audit["latest_applied_revision"] = draft_record.revision
                    audit["last_applied_target_id"] = target_id
                    audit["last_applied_name"] = selected.name
                    audit["last_applied_before"] = {"target_id": target_id, "name": parent_item.name}
                    audit["last_applied_after"] = {"target_id": target_id, "name": selected.name}
                    audit["last_applied_at"] = datetime.now(timezone.utc).isoformat()
                    if set(applied_names) >= set(audit.get("target_ids", [])):
                        audit["proposal_applied"] = True
                        audit["applied_draft_revision"] = draft_record.revision
                        audit["proposal_applied_at"] = audit["last_applied_at"]
                    saved = draft_record
                    pending_proposal_applied = True
                else:
                    expected_current_revision = audit.get("latest_applied_revision", audit.get("expected_revision"))
                    if draft_record.revision != expected_current_revision or expected_revision != draft_record.revision:
                        raise _conflict_error("草稿已变化；为保护已有设计，此名称提案已过期。")
                    pending_proposal_applied = False

                if pending_proposal_applied:
                    pass
                else:
                    next_payload = copy.deepcopy(draft_record.payload)
                    if proposal.target_type in {"constellation", "constellation_group"}:
                        numeric = next_payload.get("numeric")
                        stage_c = next_payload.get("stage_c_proposal")
                        if not isinstance(numeric, Mapping) and isinstance(stage_c, Mapping):
                            stage_c = copy.deepcopy(dict(stage_c))
                            constellations = list(stage_c.get("constellations", []))
                            current = next((value for value in constellations if isinstance(value, Mapping) and value.get("id") == target_id), None)
                            replacement = dict(current) if current is not None else {"id": target_id, "name": "", "effect": ""}
                            replacement["name"] = selected.name
                            if current is None:
                                constellations.append(replacement)
                            else:
                                constellations = [replacement if isinstance(value, Mapping) and value.get("id") == target_id else value for value in constellations]
                            stage_c["constellations"] = constellations
                            next_payload["stage_c_proposal"] = stage_c
                            numeric = None
                        elif not isinstance(numeric, Mapping):
                            numeric = {"schema_version": "combat_authoring_numeric_ir_v1", "values": [], "constellations": [], "rotations": []}
                        if numeric is not None:
                            numeric = copy.deepcopy(dict(numeric))
                            constellations = list(numeric.get("constellations", []))
                            constellation = next((value for value in constellations if isinstance(value, Mapping) and value.get("id") == target_id), None)
                            if constellation is None:
                                constellation = {"id": target_id, "name": "", "effect": ""}
                                constellations.append(constellation)
                            replacement = dict(constellation)
                            replacement["name"] = selected.name
                            numeric["constellations"] = [replacement if isinstance(value, Mapping) and value.get("id") == target_id else value for value in constellations]
                            next_payload["numeric"] = numeric
                    else:
                        skills = copy.deepcopy(next_payload.get("skills", {}))
                        skill = dict(skills[target_id])
                        skill["name"] = selected.name
                        skills[target_id] = skill
                        next_payload["skills"] = skills
                    next_payload["finalization"] = {"status": "IN_PROGRESS", "finalized_at": None, "finalized_revision": None}
                    validated = CombatAuthoringDraftV1.model_validate(next_payload)
                    saved = unit.combat_skillkit_drafts.update(
                        draft_record.draft_id,
                        draft_record.revision,
                        payload=validated.model_dump(mode="json"),
                        source_fingerprint=draft_record.source_fingerprint,
                    )
                    applied_names[target_id] = selected.name
                    audit["applied_names"] = applied_names
                    audit["latest_applied_revision"] = saved.revision
                    audit["last_applied_target_id"] = target_id
                    audit["last_applied_name"] = selected.name
                    audit["last_applied_before"] = {"target_id": target_id, "name": before_name}
                    audit["last_applied_after"] = {"target_id": target_id, "name": selected.name}
                    audit["last_applied_at"] = datetime.now(timezone.utc).isoformat()
                    if set(applied_names) >= set(audit.get("target_ids", [])):
                        audit["proposal_applied"] = True
                        audit["applied_draft_revision"] = saved.revision
                        audit["proposal_applied_at"] = audit["last_applied_at"]

                if proposal.target_type == "constellation":
                    _sync_constellation_name_reviews_after_accept(
                        audits,
                        target_id=target_id,
                        source_attempt_id=source_constellation_attempt_id,
                        before_name=before_name,
                        accepted_name=selected.name,
                        old_draft_revision=draft_record.revision,
                        new_draft_revision=saved.revision,
                        accepted_attempt_id=attempt_id,
                    )
                unit.combat_skillkit_generation_runs.update(
                    run_id,
                    expected_revision=run.revision,
                    audits=audits,
                )
        except PersistenceWriteConflictError:
            raise _conflict_error("草稿已被其他编辑更新；请重新载入后检查名称。") from None
        refreshed_run = self.get_ai_generation_run(run_id)
        return {"draft": self._authoring_draft_payload(saved), "generation_run": refreshed_run}

    def _apply_authoring_name_proposal_selections(
        self,
        run_id: str,
        attempt_id: str,
        payload: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Resolve selected group names atomically across saved and pending layers."""

        if not isinstance(attempt_id, str) or not re.fullmatch(r"[a-f0-9]{32}", attempt_id):
            raise _request_error("提案标识不正确。")
        expected_revision = payload.get("expected_revision")
        selections = payload.get("selections")
        if isinstance(expected_revision, bool) or not isinstance(expected_revision, int):
            raise _request_error("expected_revision 必须是整数。")
        if not isinstance(selections, list) or not selections or len(selections) > 6:
            raise _request_error("至少选择一条 C1–C6 名称处理项。")
        normalized: list[dict[str, Any]] = []
        seen_targets: set[str] = set()
        for selection in selections:
            if not isinstance(selection, Mapping):
                raise _request_error("名称处理项格式不正确。")
            target_id = selection.get("target_id")
            decision = selection.get("decision", "APPLY")
            candidate_index = selection.get("candidate_index")
            if target_id not in {f"C{index}" for index in range(1, 7)} or target_id in seen_targets:
                raise _request_error("名称处理项目标无效或重复。")
            if decision not in {"APPLY", "KEEP_CURRENT"}:
                raise _request_error("名称处理决策只允许 APPLY 或 KEEP_CURRENT。")
            if decision == "APPLY" and (
                isinstance(candidate_index, bool)
                or not isinstance(candidate_index, int)
                or candidate_index < 0
            ):
                raise _request_error("名称候选序号不正确。")
            seen_targets.add(target_id)
            normalized.append({
                "target_id": target_id,
                "decision": decision,
                "candidate_index": candidate_index,
            })

        try:
            with PersistenceUnitOfWork(self.database_path) as unit:
                run = _get_generation_run(unit, run_id)
                draft_record = next((record for record in unit.combat_skillkit_drafts.list()
                                     if record.schema_version == "combat_authoring_draft_v1"
                                     and record.payload.get("run_id") == run_id), None)
                if draft_record is None:
                    raise _request_error("创作草稿不存在，无法处理整组名称。")
                if draft_record.revision != expected_revision:
                    raise _conflict_error("草稿已更新；请刷新后重新选择批量命名结果。")
                audits = copy.deepcopy(run.audits)
                audit = next((item for item in audits if isinstance(item, dict) and item.get("attempt_id") == attempt_id), None)
                if (
                    audit is None
                    or audit.get("stage") != "authoring_name"
                    or audit.get("target_type") != "constellation_group"
                    or audit.get("proposal_rejected") is True
                    or audit.get("proposal_superseded") is True
                    or audit.get("proposal_applied") is True
                ):
                    raise _conflict_error("整组命名提案不存在或已处理。")
                latest_revision = audit.get("latest_applied_revision", audit.get("expected_revision"))
                proposal = CombatAuthoringNameIRV1.model_validate(audit.get("proposal_payload"))
                proposal_items = {item.target_id: item for item in proposal.items}
                applied_names = audit.get("applied_names")
                applied_names = dict(applied_names) if isinstance(applied_names, Mapping) else {}
                kept_names = audit.get("kept_names")
                kept_names = dict(kept_names) if isinstance(kept_names, Mapping) else {}
                source_attempt_ids = audit.get("constellation_source_attempt_ids")
                source_attempt_ids = source_attempt_ids if isinstance(source_attempt_ids, Mapping) else {}
                if expected_revision != latest_revision and any(
                    source_attempt_ids.get(item["target_id"]) is None for item in normalized
                ):
                    raise _conflict_error("草稿修订已变化；已保存命座名称部分已过期。")

                next_payload = copy.deepcopy(draft_record.payload)
                saved_name_changes: dict[str, str] = {}
                resolutions: list[dict[str, Any]] = []
                for selection in normalized:
                    target_id = selection["target_id"]
                    decision = selection["decision"]
                    item = proposal_items.get(target_id)
                    if item is None:
                        raise _request_error("该命座不属于本次整组名称提案。")
                    if target_id in applied_names or target_id in kept_names:
                        raise _conflict_error(f"{target_id} 名称已处理；请刷新后选择未处理项。")
                    source_attempt_id = source_attempt_ids.get(target_id)
                    parent_candidate = None
                    if source_attempt_id is not None:
                        if not isinstance(source_attempt_id, str):
                            raise _conflict_error(f"{target_id} 的来源提案标识无效。")
                        parent_candidate = _pending_constellation_proposal_candidate(
                            audits,
                            source_attempt_id,
                            target_id,
                        )
                        if parent_candidate is None:
                            raise _conflict_error(f"{target_id} 待审命座已变化或结束；名称没有写入。")
                    current_name = (
                        parent_candidate[2].name
                        if parent_candidate is not None
                        else _authoring_name_from_payload(draft_record.payload, target_id)
                    )
                    if decision == "KEEP_CURRENT":
                        kept_names[target_id] = current_name
                        resolutions.append({
                            "target_id": target_id,
                            "decision": decision,
                            "name": current_name,
                            "before": current_name,
                            "source_attempt_id": source_attempt_id,
                            "rejected_names": [candidate.name for candidate in item.candidates],
                        })
                        continue

                    candidate_index = selection["candidate_index"]
                    if candidate_index >= len(item.candidates):
                        raise _request_error("所选名称候选序号不属于该命座。")
                    selected = item.candidates[candidate_index]
                    _assert_audit_name_allowed(audit, target_id, selected.name)
                    if (
                        audit.get("name_policy_version") == _CONSTELLATION_NAME_POLICY_VERSION
                        and _skill_name_uses_segment_joiner(selected.name)
                    ):
                        raise WebApplicationError(
                            "COMBAT_AUTHORING_NAME_HARD_ERROR",
                            "HARD_ERROR：命座名称禁止使用分隔符机械拼接。",
                            status_code=422,
                            stage="authoring_name",
                            retryable=False,
                            details={"severity": "HARD_ERROR", "rule_code": _SKILL_NAME_HARD_RULE},
                        )
                    if parent_candidate is not None:
                        parent_audit, parent_numeric, parent_item = parent_candidate
                        updated_item = parent_item.model_copy(update={"name": selected.name})
                        parent_audit["proposal_payload"] = parent_numeric.model_copy(update={
                            "constellations": [
                                updated_item if value.id == target_id else value
                                for value in parent_numeric.constellations
                            ],
                        }).model_dump(mode="json")
                        edits = parent_audit.get("constellation_edits")
                        edits = list(edits) if isinstance(edits, list) else []
                        edits.append({
                            "target_id": target_id,
                            "before": parent_item.model_dump(mode="json"),
                            "after": updated_item.model_dump(mode="json"),
                            "edited_fields": ["name"],
                            "source": "batch_ai_name_proposal",
                            "name_proposal_attempt_id": attempt_id,
                            "at": datetime.now(timezone.utc).isoformat(),
                        })
                        parent_audit["constellation_edits"] = edits
                    else:
                        _replace_authoring_constellation_name(next_payload, target_id, selected.name)
                        saved_name_changes[target_id] = selected.name
                    applied_names[target_id] = selected.name
                    resolutions.append({
                        "target_id": target_id,
                        "decision": decision,
                        "name": selected.name,
                        "before": current_name,
                        "source_attempt_id": source_attempt_id,
                    })

                if saved_name_changes:
                    next_payload["finalization"] = {
                        "status": "IN_PROGRESS",
                        "finalized_at": None,
                        "finalized_revision": None,
                    }
                    validated = CombatAuthoringDraftV1.model_validate(next_payload)
                    saved = unit.combat_skillkit_drafts.update(
                        draft_record.draft_id,
                        draft_record.revision,
                        payload=validated.model_dump(mode="json"),
                        source_fingerprint=draft_record.source_fingerprint,
                    )
                else:
                    saved = draft_record

                audit["applied_names"] = applied_names
                audit["kept_names"] = kept_names
                audit["latest_applied_revision"] = saved.revision
                audit["last_name_resolutions"] = resolutions
                audit["last_applied_at"] = datetime.now(timezone.utc).isoformat()
                for resolution in resolutions:
                    if resolution["decision"] == "APPLY":
                        _sync_constellation_name_reviews_after_accept(
                            audits,
                            target_id=resolution["target_id"],
                            source_attempt_id=resolution.get("source_attempt_id"),
                            before_name=resolution["before"],
                            accepted_name=resolution["name"],
                            old_draft_revision=draft_record.revision,
                            new_draft_revision=saved.revision,
                            accepted_attempt_id=attempt_id,
                        )
                    else:
                        _sync_rejected_constellation_name_reviews(
                            audits,
                            target_id=resolution["target_id"],
                            source_attempt_id=resolution.get("source_attempt_id"),
                            before_name=resolution["before"],
                            rejected_names=resolution.get("rejected_names", []),
                            rejected_attempt_id=attempt_id,
                        )
                last_applied = next(
                    (item for item in reversed(resolutions) if item.get("decision") == "APPLY"),
                    None,
                )
                if last_applied is not None:
                    audit["last_applied_target_id"] = last_applied["target_id"]
                    audit["last_applied_name"] = last_applied["name"]
                    audit["last_applied_before"] = {
                        "target_id": last_applied["target_id"],
                        "name": last_applied["before"],
                    }
                    audit["last_applied_after"] = {
                        "target_id": last_applied["target_id"],
                        "name": last_applied["name"],
                    }
                target_ids = set(audit.get("target_ids", []))
                if target_ids and (set(applied_names) | set(kept_names)) >= target_ids:
                    audit["proposal_resolved"] = True
                    audit["proposal_resolved_at"] = audit["last_applied_at"]
                if target_ids and set(applied_names) >= target_ids:
                    audit["proposal_applied"] = True
                    audit["applied_draft_revision"] = saved.revision
                    audit["proposal_applied_at"] = audit["last_applied_at"]
                unit.combat_skillkit_generation_runs.update(
                    run_id,
                    expected_revision=run.revision,
                    audits=audits,
                )
        except PersistenceWriteConflictError:
            raise _conflict_error("草稿或提案已被其他编辑更新；请刷新后确认命名结果。") from None

        refreshed_run = self.get_ai_generation_run(run_id)
        return {"draft": self._authoring_draft_payload(saved), "generation_run": refreshed_run}

    def _authoring_mechanic_source(self, run: Any, draft: Mapping[str, Any]) -> Mapping[str, Any]:
        """Read the linked recovery artifact without rewriting it or the saved draft."""
        failure = run.error.get("details", {}) if isinstance(run.error, Mapping) else {}
        if not isinstance(failure, Mapping):
            failure = {}
        failure_artifact_id = None
        if failure.get("diagnostic_artifact_stage") == "skill_mechanics":
            failure_artifact_id = failure.get("source_artifact_id") or failure.get("diagnostic_artifact_id")
        artifact_id = failure_artifact_id or draft["draft"].get("source_artifact_id")
        if not artifact_id:
            for audit in reversed(run.audits):
                if (
                    isinstance(audit, Mapping)
                    and audit.get("stage") == "skill_mechanics"
                    and audit.get("outcome") == "SUCCEEDED"
                    and isinstance(audit.get("source_mechanic_intent_ir"), Mapping)
                ):
                    return audit["source_mechanic_intent_ir"]
            if isinstance(run.skill_proposal, Mapping):
                return run.skill_proposal
            return {}  # Manual drafts have readable context but no typed evidence.
        if self.response_artifact_store is None:
            raise _request_error("草稿关联的机制原文不可读取；没有发起模型调用。")
        try:
            artifact = self.response_artifact_store.load(artifact_id, expected_run_id=run.run_id, preserve_expired=True, allow_expired=True)
            source = artifact.get("structured_output")
            if source is None:
                source = json.loads(artifact.get("raw_response", ""))
        except (StageResponseArtifactError, json.JSONDecodeError) as error:
            reason = error.reason_code if isinstance(error, StageResponseArtifactError) else "JSON_INVALID"
            raise _request_error(f"无法读取草稿关联的机制原文（{reason}）；没有发起模型调用。") from None
        if artifact.get("stage") != "skill_mechanics" or artifact.get("truncated") or not isinstance(source, Mapping) or not isinstance(source.get("skills"), Mapping):
            raise _request_error("关联工件没有完整技能机制；没有发起模型调用。")
        if source.get("schema_version") == COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1:
            return source
        # This existing normalizer preserves semantics, including the recorded
        # normal_attack alias. Raw artifacts remain untouched.
        normalized, _ = normalize_stage_b_response_v2(source, concept_ir_from_payload(draft["draft"]["core_concept"]))
        return normalized

    def propose_authoring_skill(self, run_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Propose one skill with at most one correction, never applying it implicitly."""

        run = self._load_generation_run(run_id)
        draft = self.get_authoring_draft(run_id)
        slot = payload.get("slot")
        if draft is None or slot not in ALL_SKILL_SLOTS:
            raise _request_error("请选择已有创作草稿中的技能槽。")
        if payload.get("expected_revision") != draft["revision"]:
            raise _conflict_error("草稿已更新，请重新载入后再生成局部提案。")
        instruction = payload.get("instruction", "")
        if not isinstance(instruction, str) or len(instruction) > 1000:
            raise _request_error("修改要求必须为不超过 1000 字的文本。")
        try:
            saved_concept = concept_ir_from_payload(draft["draft"]["core_concept"])
        except (ValidationError, CreativeIRValidationError, TypeError, AttributeError):
            raise _request_error("缺少可用的已保存核心玩法；请先完成核心玩法，再设计局部技能。") from None
        source = self._authoring_mechanic_source(run, draft)
        saved_mechanics = _saved_authoring_mechanic_context(
            run, draft, source_payload=source, replacing_skill_slot=slot
        )
        local_contract = _authoring_skill_mechanic_contract(saved_concept, slot)
        request_id = payload.get("request_id")
        if request_id is None:
            request_id = uuid4().hex
        elif not isinstance(request_id, str) or not re.fullmatch(r"[a-f0-9]{32}", request_id):
            raise _request_error("技能提案 request_id 格式不正确。")
        request_fingerprint = _content_sha256({
            "slot": slot,
            "instruction": instruction,
            "expected_revision": draft["revision"],
        })
        creative_context = self._character_creative_context(
            run,
            task_goal="只创建或修改目标技能；本次主动设计可改变先前 R 不配置的决定。把人物性格用于表达和表现设计，保留目标外机制、数值、技能和命座。",
            user_supplement=instruction,
            draft_revision=draft["revision"],
            current_source=True,
        )
        context_trace = _creative_context_trace({"character_creative_context": creative_context})
        allow_unapplied_retry = payload.get("allow_unapplied_retry") is True
        attempt_id = uuid4().hex
        reused_proposal: dict[str, Any] | None = None
        with PersistenceUnitOfWork(self.database_path) as unit:
            current = _get_generation_run(unit, run_id)
            previous_request = next((
                item for item in reversed(current.audits)
                if isinstance(item, Mapping)
                and item.get("stage") == "authoring_skill"
                and item.get("request_id") == request_id
            ), None)
            if previous_request is not None:
                if previous_request.get("request_fingerprint") != request_fingerprint:
                    raise _conflict_error("同一 request_id 不能复用到不同的技能提案内容。")
                if previous_request.get("attempt_state") == "STARTING":
                    raise _conflict_error("同一技能提案请求仍在执行；没有创建新的 Provider 调用。")
                proposal_payload = previous_request.get("proposal_payload")
                if (
                    previous_request.get("attempt_state") != "COMPLETED"
                    or previous_request.get("outcome") != "SUCCEEDED"
                    or not isinstance(proposal_payload, Mapping)
                ):
                    raise _conflict_error("同一技能提案请求已结束但没有可恢复结果；请用新的操作重新请求。")
                reused_proposal = {
                    "attempt_id": previous_request.get("attempt_id"),
                    "expected_revision": previous_request.get("expected_revision"),
                    "slot": previous_request.get("target_slot"),
                    "skill": copy.deepcopy(dict(proposal_payload)),
                }
            if reused_proposal is not None:
                pass
            else:
                if any(isinstance(item, Mapping) and item.get("stage") == "authoring_skill" and item.get("attempt_state") == "STARTING" for item in current.audits):
                    raise _conflict_error("已有局部技能请求正在执行或结果未知，请先核对调用记录。")
                current_authoring_draft = unit.combat_skillkit_drafts.get(draft["draft_id"])
                if current_authoring_draft.revision != draft["revision"]:
                    raise _conflict_error("创作草稿刚刚更新，请重新载入后再请求局部提案。")
                current_skill = current_authoring_draft.payload.get("skills", {}).get(slot)
                slot_is_missing = not _authoring_skill_is_complete(current_skill)
                prior_unapplied_attempt = any(
                    isinstance(item, Mapping)
                    and item.get("stage") == "authoring_skill"
                    and item.get("target_slot") == slot
                    and (
                        item.get("attempt_state") == "INTERRUPTED_UNKNOWN"
                        or (
                            item.get("attempt_state") == "COMPLETED"
                            and item.get("outcome") == "SUCCEEDED"
                            and not item.get("proposal_applied")
                        )
                    )
                    for item in current.audits
                )
                if slot_is_missing and prior_unapplied_attempt and not allow_unapplied_retry:
                    raise WebApplicationError(
                        "COMBAT_AUTHORING_UNAPPLIED_PROPOSAL_REQUIRES_CONSENT",
                        "上次技能请求的提案未保存，或中断时调用结果未知。再次请求前需要明确授权。",
                        status_code=409,
                        stage="skill_mechanics",
                        retryable=False,
                        details={"reason_code": "UNAPPLIED_OR_UNKNOWN_SKILL_PROPOSAL", "target_slot": slot},
                    )
                audits = copy.deepcopy(current.audits)
                audits.append({"stage": "authoring_skill", "target_slot": slot, "expected_revision": draft["revision"], "attempt_id": attempt_id, "request_id": request_id, "request_fingerprint": request_fingerprint, "attempt_kind": "USER_SKILL_PROPOSAL", "attempt_state": "STARTING", "provider_call_status": "UNKNOWN", "outcome": "UNKNOWN", "creative_context_trace": context_trace})
                unit.combat_skillkit_generation_runs.update(run_id, expected_revision=current.revision, audits=audits)
        if reused_proposal is not None:
            return {
                **reused_proposal,
                "request_id": request_id,
                "provider_call_count": 0,
                "reused_existing_proposal": True,
                "status": "REVIEW_REQUIRED",
            }
        provider = self._provider_configuration()
        model = self._build_model(provider)
        prompt = AgentPrompt(
            system_contract=_with_combat_generation_quality_contract(
                "只设计指定技能槽，输出 combat_authoring_skill_intent_ir_v1；保留现有角色设计和其他技能不变。"
                "这是用户主动创建或修改技能的请求：skill.status 必须为 DEFINED，不能返回 NO_SKILL。"
                "existing_draft.r_status=NO_SKILL 只是先前决定，不限制本次重新设计 R。"
                "提供完整名称、动作表现、输入/触发、效果、合法动作、冷却或使用限制及与已保存技能的联动。"
                "动作输出 kind、timing_intent 和正确类型的 ResourceReference/StateReference；严禁输出 machine_event 或通用 reference_id。"
                "编译器会把 timing_intent 映射为当前 Runtime 事件，再用共享 Action/Event 校验；不能猜测或替换事件。"
                "新建或修改 R 不必获得或消费任何核心资源；只有 local_skill_contract 明确授权时才可使用资源。"
                "R 可以通过独立攻击、状态操作或支援已保存循环实现新作用，不复制其他技能的整套效果。"
                "资源绑定不允许 R 时，设计不依赖该资源的完整效果，不修改 Stage A 或其他技能。"
                "R 的所有实际效果都必须映射到 Runtime 消费者；timing_intent 为空时必须填写 runtime_gap，若 R 没有可执行效果则整体失败，不可伪装成功。"
                "若 R 创建状态后要等待后续 direct_hit，使用 lifecycle=persistent（无 expires_on_intent），并由 reactive_damage 的消费或清除操作结束；不要设置 event_bound/direct_hit。"
                "普通 Skill Action 的 state_consumed 是同一技能真实 state_consume 的结果，必须引用可创建的已声明状态；跨技能后续命中条件伤害改用 reactive_damage。ResourceReference 不能用作 StateReference。"
                "resource_spend 不会产生 state_consumed 事件；不能把资源消费收益伪装成状态消费伤害。"
                "若伤害需要在后续普攻、E、Q 或其他技能命中时按状态触发，必须用 skill.reactive_damage 声明 State 与 source_skill_slots；不能把后续事件写成当前 R 的 Mode。"
                "reactive_damage 由编译器映射到 Generic Runtime 的 direct_hit + state_exists + skill_slot；消费状态时在同一事务中结算伤害后清除。状态必须有可执行创建动作，且不得在 direct_hit 条件检查前过期。"
                "字段长度遵守 Schema（技能说明最多120字）；具体机制分配到合法动作，不能用空 timing_intent 代替尚未实现的延迟效果。"
                "局部技能契约不支持的复杂机制必须明确报 Runtime GAP；不能省略核心效果、编造状态来源或执行证据。"
            ),
            character=_combat_designer_character_view(run.character_id, run.base_kit["display_name"]),
            runtime=_combat_designer_runtime_view(),
            messages=(ConversationMessage("user", "补充指定技能，保留现有设计，输出供用户审核的提案。"),),
            available_tools=(),
            session_id=f"combat-designer-{run.run_id}-skill-{slot}",
            turn_number=1,
            response_format=COMBAT_AUTHORING_SKILL_INTENT_IR_V1,
            invocation_purpose="combat_skillkit_skill_mechanics",
            max_output_tokens=COMPACT_OUTPUT_TOKEN_BUDGETS["skill_mechanics"],
            authoring_payload={
                "brief": run.brief, "target_slot": slot,
                "target_operation": "modify" if _authoring_skill_is_complete(draft["draft"]["skills"].get(slot)) else "create",
                "required_status": "DEFINED", "instruction": instruction,
                "character_creative_context": creative_context, "existing_draft": draft["draft"],
                "mechanic_contract": stage_b_mechanic_intent_contract(saved_concept),
                "local_skill_contract": local_contract,
                "conditioned_damage_runtime_contract": conditioned_damage_runtime_contract(),
                "verified_saved_mechanics": {
                    "skills": {key: _skill_mechanic_intent_context(value) for key, value in saved_mechanics.skills.items()},
                    "states": [
                        _state_mechanic_intent_context(state)
                        for state in saved_mechanics.states
                        if state.state_id not in saved_mechanics.state_namespace_conflicts
                    ],
                    "blocked_state_namespace_ids": list(saved_mechanics.state_namespace_conflicts),
                    "generic_mechanic_program": saved_mechanics.mechanic_program,
                    "read_error": saved_mechanics.source_validation_error,
                },
                "runtime_state_creation_paths": saved_mechanics.state_creation_paths,
                "blocked_state_creation_paths": saved_mechanics.blocked_state_creation_paths,
                "mechanic_context_coverage": {
                    "typed_slots": list(saved_mechanics.skills),
                    "readable_only_slots": [key for key in draft["draft"]["skills"] if key not in saved_mechanics.skills],
                    "rule": "读取全部已保存技能原文；只有与当前草稿仍匹配的 typed 机制可证明状态来源，不能用历史失效 IR 或文字猜测前置。",
                },
            },
        )
        turn = None
        try:
            with default_invocation_context(budget_seconds=90.0):
                turn = model.generate(prompt)
            proposal = _validate_authoring_skill_proposal(run, draft, slot, turn.structured_output, saved_mechanics=saved_mechanics)
        except Exception as error:
            artifact = self._save_stage_response_artifact(
                run, "skill_mechanics", prompt.response_format,
                structured_output=getattr(turn, "structured_output", None),
                raw_response=getattr(turn, "text", None) if turn is not None else getattr(error, "private_raw_response", None),
            )
            self._finish_authoring_skill_attempt(run_id, attempt_id, {"outcome": "FAILED", "provider_call_status": "RESPONSE_RECEIVED" if turn is not None else "UNKNOWN", "exception_type": type(error).__name__, "field_errors": _authoring_skill_field_errors(error, slot) if turn is not None else [], "creative_context_trace": context_trace, **artifact})
            if turn is not None and isinstance(error, (ValidationError, ValueError)):
                return self._repair_authoring_skill(run, draft, slot, model, provider, prompt, turn, request_id, request_fingerprint, error, saved_mechanics)
            raise WebApplicationError(
                "COMBAT_AUTHORING_SKILL_PROPOSAL_FAILED", "局部技能提案未通过校验；现有草稿未修改。",
                status_code=422, stage="skill_mechanics", retryable=False,
                details={"exception_type": type(error).__name__, "provider_call_status": "UNKNOWN"},
            ) from None
        audit = _stage_invocation_audit(
            "authoring_skill", turn.invocation, provider=provider.route.provider_id,
            model=provider.route.model_id, response_contract=prompt.response_format,
            output_token_budget=COMPACT_OUTPUT_TOKEN_BUDGETS["skill_mechanics"], outcome="SUCCEEDED",
        )
        audit["target_slot"] = slot
        extracted = extract_authoring_draft({"skills": {slot: proposal.skill.model_dump(mode="json")}}, run_id)
        skill_payload = extracted.skills[slot].model_dump(mode="json")
        skill_payload = _append_reactive_damage_review_text(skill_payload, proposal.source_intent)
        skill_payload = bind_authoring_skill_mechanic(
            extracted.skills[slot].model_copy(update={"actions": skill_payload["actions"]}),
            proposal.skill,
        ).model_dump(mode="json")
        audit["expected_revision"] = draft["revision"]
        audit["proposal_payload"] = skill_payload
        audit["proposal_ir"] = proposal.model_dump(mode="json")
        if proposal.source_intent is not None:
            audit["proposal_ir"]["source_intent_ir"] = copy.deepcopy(dict(proposal.source_intent))
            audit["proposal_state_definitions"] = [state.model_dump(mode="json") for state in proposal.state_definitions]
            audit["proposal_mechanic_program"] = proposal.mechanic_program.model_dump(mode="json") if proposal.mechanic_program is not None else None
        audit["creative_context_trace"] = context_trace
        stored_skill = current_authoring_draft.payload.get("skills", {}).get(slot)
        if isinstance(stored_skill, Mapping):
            before_skill = extract_authoring_draft({"skills": {slot: stored_skill}}, run_id).skills[slot]
            audit["proposal_before_payload"] = before_skill.model_dump(mode="json")
        else:
            audit["proposal_before_payload"] = {"name": "", "description": "", "trigger": "", "actions": []}
        self._finish_authoring_skill_attempt(run_id, attempt_id, audit)
        return {"attempt_id": attempt_id, "request_id": request_id, "slot": slot, "expected_revision": draft["revision"], "skill": skill_payload, "provider_call_count": 1, "status": "REVIEW_REQUIRED"}

    def _repair_authoring_skill(
        self,
        run: Any,
        draft: Mapping[str, Any],
        slot: str,
        model: Any,
        provider: Any,
        prompt: AgentPrompt,
        original_turn: Any,
        request_id: str,
        request_fingerprint: str,
        validation_error: Exception,
        saved_mechanics: SimpleNamespace,
    ) -> dict[str, Any]:
        """Reserve at most one correction for the user's single-skill request."""
        attempt_id = uuid4().hex
        with PersistenceUnitOfWork(self.database_path) as unit:
            current = _get_generation_run(unit, run.run_id)
            audits = copy.deepcopy(current.audits)
            audits.append({"stage": "authoring_skill", "target_slot": slot, "expected_revision": draft["revision"], "attempt_id": attempt_id, "request_id": request_id, "request_fingerprint": request_fingerprint, "attempt_kind": "USER_SKILL_REPAIR", "attempt_state": "STARTING", "provider_call_status": "UNKNOWN", "outcome": "UNKNOWN", "creative_context_trace": _creative_context_trace(prompt.authoring_payload)})
            unit.combat_skillkit_generation_runs.update(run.run_id, expected_revision=current.revision, audits=audits)
        errors = _authoring_skill_field_errors(validation_error, slot)
        original = original_turn.structured_output if isinstance(original_turn.structured_output, Mapping) else {}
        if original.get("schema_version") == COMBAT_AUTHORING_SKILL_INTENT_IR_V1:
            feedback = _authoring_skill_intent_repair_feedback(
                original,
                errors,
                prompt.authoring_payload["local_skill_contract"],
                prompt.authoring_payload.get("runtime_state_creation_paths", []),
                prompt.authoring_payload.get("blocked_state_creation_paths", []),
            )
        else:
            candidate = {"skills": {slot: original.get("skill", {})}}
            feedback = _stage_b_field_repair_feedback(candidate, errors, concept_ir_from_payload(draft["draft"]["core_concept"]))
        for item in feedback:
            if item["rule_code"] == "RESOURCE_DIRECTION_CONFLICT" and original.get("schema_version") != COMBAT_AUTHORING_SKILL_INTENT_IR_V1:
                item["allowed_timing_intents"] = [row for row in prompt.authoring_payload["local_skill_contract"]["intent_combinations"] if item["action_kind"] in row["kind"]]
                item["scope_preserving_repair"] = "当前槽无该资源权限；优先设计不使用该资源的完整效果，不改 Stage A 或其他技能。如果用户坚持资源依赖，明确报告设计冲突。"
            elif item["rule_code"] in {"STATE_CONSUMPTION_PRECONDITION_REQUIRED", "STATE_CREATION_PATH_REQUIRED", "STATE_CONSUMPTION_PATH_REQUIRED"} and original.get("schema_version") != COMBAT_AUTHORING_SKILL_INTENT_IR_V1:
                item["available_runtime_state_creation_paths"] = prompt.authoring_payload.get("runtime_state_creation_paths", [])
                item["blocked_state_creation_paths"] = prompt.authoring_payload.get("blocked_state_creation_paths", [])
                item["scope_preserving_repair"] = "核对 verified_saved_mechanics 中的状态生命周期与可执行创建/消费来源；没有合法前置时重设计效果，不虚构引用，不仅改事件枚举。"
        correction_instruction = (
            "按全部 field_errors 和 field_repair_feedback 修正同一技能，保留有效效果与核心玩法。"
            "资源越权优先改成不依赖核心资源的完整设计；状态无合法来源时重设计该效果，不能伪造引用。"
            "不能只改 timing_intent、置空触发或删除有效效果来过校验。必须返回 DEFINED。"
        )
        if any(item.get("required_reexpression_field") == "skill.reactive_damage" for item in feedback):
            correction_instruction += (
                "本次失败的 Mode 伤害实际意图是后续技能事件上的状态条件效果；请把同一效果迁移到 skill.reactive_damage，"
                "逐项填写 state、真实 source_skill_slots、target、unit 和是否消费。Mode 不能监听后续技能事件；"
                "若状态来源、生命周期或 direct_hit 来源不合法，明确返回对应错误，不要伪造替代效果。"
            )
        repair_prompt = replace(
            prompt,
            messages=(*prompt.messages, ConversationMessage("user", correction_instruction)),
            authoring_payload={**dict(prompt.authoring_payload or {}), "previous_skill_proposal": original_turn.structured_output,
                               "field_errors": errors,
                               "field_repair_feedback": feedback},
        )
        repaired_turn = None
        try:
            with default_invocation_context(budget_seconds=90.0):
                repaired_turn = model.generate(repair_prompt)
            proposal = _validate_authoring_skill_proposal(run, draft, slot, repaired_turn.structured_output, saved_mechanics=saved_mechanics)
        except Exception as error:
            artifact = self._save_stage_response_artifact(run, "skill_mechanics", prompt.response_format, structured_output=getattr(repaired_turn, "structured_output", None), raw_response=getattr(repaired_turn, "text", None) if repaired_turn is not None else getattr(error, "private_raw_response", None))
            self._finish_authoring_skill_attempt(run.run_id, attempt_id, {"outcome": "FAILED", "provider_call_status": "RESPONSE_RECEIVED" if repaired_turn is not None else "UNKNOWN", "exception_type": type(error).__name__, "field_errors": _authoring_skill_field_errors(error, slot) if repaired_turn is not None else [], "creative_context_trace": _creative_context_trace(prompt.authoring_payload), **artifact})
            raise WebApplicationError("COMBAT_AUTHORING_SKILL_PROPOSAL_FAILED", "技能提案及一次自动纠错均未通过校验；草稿未修改。请查看具体字段。", status_code=422, stage="skill_mechanics", retryable=False,
                                      details={"field_errors": _authoring_skill_field_errors(error, slot), "max_provider_calls": 2}) from None
        audit = _stage_invocation_audit("authoring_skill", repaired_turn.invocation, provider=provider.route.provider_id, model=provider.route.model_id, response_contract=prompt.response_format, output_token_budget=COMPACT_OUTPUT_TOKEN_BUDGETS["skill_mechanics"], outcome="SUCCEEDED")
        audit["target_slot"] = slot
        extracted = extract_authoring_draft({"skills": {slot: proposal.skill.model_dump(mode="json")}}, run.run_id)
        skill_payload = extracted.skills[slot].model_dump(mode="json")
        skill_payload = _append_reactive_damage_review_text(skill_payload, proposal.source_intent)
        skill_payload = bind_authoring_skill_mechanic(
            extracted.skills[slot].model_copy(update={"actions": skill_payload["actions"]}),
            proposal.skill,
        ).model_dump(mode="json")
        audit["expected_revision"] = draft["revision"]
        audit["proposal_payload"] = skill_payload
        audit["proposal_ir"] = proposal.model_dump(mode="json")
        if proposal.source_intent is not None:
            audit["proposal_ir"]["source_intent_ir"] = copy.deepcopy(dict(proposal.source_intent))
            audit["proposal_state_definitions"] = [state.model_dump(mode="json") for state in proposal.state_definitions]
            audit["proposal_mechanic_program"] = proposal.mechanic_program.model_dump(mode="json") if proposal.mechanic_program is not None else None
        audit["creative_context_trace"] = _creative_context_trace(prompt.authoring_payload)
        prior_skill = draft.get("draft", {}).get("skills", {}).get(slot)
        if isinstance(prior_skill, Mapping):
            before_skill = extract_authoring_draft({"skills": {slot: prior_skill}}, run.run_id).skills[slot]
            audit["proposal_before_payload"] = before_skill.model_dump(mode="json")
        else:
            audit["proposal_before_payload"] = {"name": "", "description": "", "trigger": "", "actions": []}
        self._finish_authoring_skill_attempt(run.run_id, attempt_id, audit)
        return {"attempt_id": attempt_id, "request_id": request_id, "slot": slot, "expected_revision": draft["revision"], "skill": skill_payload, "provider_call_count": 2, "status": "REVIEW_REQUIRED"}

    def propose_authoring_numeric(self, run_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Propose numbers and constellations from the saved draft without compiling AST."""
        run = self._load_generation_run(run_id)
        draft = self.get_authoring_draft(run_id)
        if draft is None or payload.get("expected_revision") != draft["revision"]:
            raise _conflict_error("草稿不存在或已更新，请重新载入。")
        instruction = payload.get("instruction", "")
        if not isinstance(instruction, str) or len(instruction) > 1000:
            raise _request_error("数值要求必须为不超过 1000 字的文本。")
        target_authoring_id = payload.get("target_authoring_id")
        repair_target_id = payload.get("repair_target_id")
        repair_source_attempt_id = payload.get("repair_source_attempt_id")
        repair_source_authoring_id = payload.get("repair_source_authoring_id")
        target_constellation_id = payload.get("target_constellation_id")
        candidate_parent_attempt_id = payload.get("candidate_parent_attempt_id")
        proposal_scope = payload.get("proposal_scope", "all")
        is_numeric_target_repair = repair_target_id is not None
        if not isinstance(proposal_scope, str) or proposal_scope not in {"all", "constellations", "numbers"}:
            raise _request_error("提案范围不正确。")
        if target_authoring_id is not None and (not isinstance(target_authoring_id, str) or not re.fullmatch(r"[a-z][a-z0-9_]{1,79}", target_authoring_id)):
            raise _request_error("数值目标标识不正确。")
        if is_numeric_target_repair:
            if (
                not isinstance(repair_target_id, str)
                or not re.fullmatch(r"[a-z][a-z0-9_]{1,119}", repair_target_id)
                or target_authoring_id is not None
                or target_constellation_id is not None
                or proposal_scope not in {"all", "numbers"}
                or payload.get("completion_only") is True
                or payload.get("redesign_existing", False) is True
            ):
                raise _request_error("局部数值修复必须指定一个机制目标，不能同时修改其他内容。")
            if repair_source_attempt_id is not None and (
                not isinstance(repair_source_attempt_id, str)
                or not re.fullmatch(r"[a-f0-9]{32}", repair_source_attempt_id)
            ):
                raise _request_error("局部数值修复的来源提案标识不正确。")
            if repair_source_authoring_id is not None and (
                not isinstance(repair_source_authoring_id, str)
                or not re.fullmatch(r"[a-z][a-z0-9_]{1,79}", repair_source_authoring_id)
                or repair_source_attempt_id is None
            ):
                raise _request_error("局部修复的现有参数选择不正确。")
        elif repair_source_attempt_id is not None or repair_source_authoring_id is not None:
            raise _request_error("现有参数来源只能用于指定机制目标的局部修复。")
        if target_constellation_id is not None and target_constellation_id not in {f"C{i}" for i in range(1, 7)}:
            raise _request_error("命座目标不正确。")
        if target_authoring_id is not None and target_constellation_id is not None:
            raise _request_error("单次局部提案只能修改一个数值或一条命座。")
        if proposal_scope != "all" and (target_authoring_id is not None or target_constellation_id is not None):
            raise _request_error("分阶段提案不能同时指定局部数值或命座。")
        allow_unapplied_retry = payload.get("allow_unapplied_retry") is True
        redesign_existing_value = payload.get("redesign_existing", False)
        if not isinstance(redesign_existing_value, bool):
            raise _request_error("redesign_existing 必须为布尔值。")
        redesign_existing = redesign_existing_value
        completion_only = payload.get("completion_only") is True
        if candidate_parent_attempt_id is not None:
            if (
                not isinstance(candidate_parent_attempt_id, str)
                or not re.fullmatch(r"[a-f0-9]{32}", candidate_parent_attempt_id)
                or target_constellation_id is None
                or target_constellation_id == "C3"
                or proposal_scope != "all"
                or completion_only
                or redesign_existing
            ):
                raise _request_error("待审命座机制重设计必须绑定未处理的非 C3 候选。")
        if completion_only and (target_authoring_id is not None or target_constellation_id is not None or proposal_scope != "all"):
            raise _request_error("只补全缺失内容的请求不能指定单个数值或命座。")
        if redesign_existing and (proposal_scope not in {"constellations", "numbers"} or completion_only):
            raise _request_error("完整重设计只能用于数值或六命座提案范围。")
        repair_catalog = None
        if is_numeric_target_repair:
            repair_catalog = build_authoring_numeric_catalog(
                CombatAuthoringDraftV1.model_validate(draft["draft"]), run.audits,
            )
            repair_target = repair_catalog.targets.get(repair_target_id)
            if repair_target is None or not repair_target.get("eligible", True):
                relevant_gap = next((
                    gap for gap in repair_catalog.gaps
                    if gap.get("target_id") == repair_target_id
                    or gap.get("field_path") == (repair_target or {}).get("field_path")
                ), None)
                message = relevant_gap.get("message") if relevant_gap else "当前机制没有可安全数值化的对应作用点；请先补齐机制定义。"
                raise WebApplicationError(
                    "COMBAT_NUMERIC_TARGET_REPAIR_REQUIRES_MECHANISM",
                    message,
                    status_code=409,
                    stage="numeric_values",
                    retryable=False,
                    details={
                        "repair_target_id": repair_target_id,
                        "target": repair_target,
                        "mechanism_gap": relevant_gap,
                        "provider_call_count": 0,
                    },
                )
        numeric_only = proposal_scope == "numbers" or target_authoring_id is not None or is_numeric_target_repair
        numeric_response_format = (
            COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2
            if target_constellation_id is None and proposal_scope != "constellations"
            else "combat_authoring_numeric_ir_v1"
        )
        creative_context = self._character_creative_context(
            run,
            task_goal=(
                "按已保存机制目录设计数值；允许新增绑定真实作用点的参数，保留已有参数身份和单位语义，不新增或改写战斗机制。"
                if numeric_only
                else "结合角色内核与技能机制提出 C1–C6 命座；任何数值仍只由已定义机制和目标决定。"
            ),
            user_supplement=instruction,
            draft_revision=draft["revision"],
            current_source=True,
            include_personality=not numeric_only,
        )
        context_trace = _creative_context_trace({"character_creative_context": creative_context})
        if proposal_scope == 'numbers' and not is_numeric_target_repair:
            current_catalog = build_authoring_numeric_catalog(CombatAuthoringDraftV1.model_validate(draft['draft']), run.audits)
            if any(gap.get('blocking_numeric') for gap in current_catalog.gaps):
                retained = self._generation_run_payload(run).get('authoring_numeric_proposal')
                if retained and retained.get('status') == 'VALIDATION_FAILED':
                    raise WebApplicationError('COMBAT_AUTHORING_NUMERIC_DESIGN_REVIEW_REQUIRED',
                        '已有数值方案已保留；请先审核未完整的机制，再免费重新验证。没有调用模型。',
                        status_code=422, stage='numeric_constellations', retryable=False,
                        details={'numeric_proposal': retained, 'provider_call_count': 0})
        attempt_id = uuid4().hex
        reusable_proposal: dict[str, Any] | None = None
        current_numeric_ids: set[str] = set()
        current_numeric_entries: dict[str, Mapping[str, Any]] = {}
        current_constellation_ids: set[str] = set()
        candidate_parent_item = None
        repair_source_values: list[dict[str, Any]] = []
        with PersistenceUnitOfWork(self.database_path) as unit:
            current = _get_generation_run(unit, run_id)
            if any(isinstance(item, Mapping) and item.get("stage") == "authoring_numeric" and item.get("attempt_state") == "STARTING" for item in current.audits):
                raise _conflict_error("已有数值提案请求正在执行或结果未知。")
            current_authoring_draft = unit.combat_skillkit_drafts.get(draft["draft_id"])
            if current_authoring_draft.revision != draft["revision"]:
                raise _conflict_error("创作草稿刚刚更新，请重新载入后再请求数值提案。")
            if is_numeric_target_repair:
                prior_local_repair = _pending_authoring_numeric_proposal(
                    current.audits,
                    draft,
                    "numbers",
                )
                if (
                    prior_local_repair is not None
                    and prior_local_repair.get("repair_target_id") == repair_target_id
                    and prior_local_repair.get("expected_revision") == current_authoring_draft.revision
                ):
                    return {
                        **prior_local_repair,
                        "provider_call_count": 0,
                        "reused_existing_proposal": True,
                        "duplicate_request_reused": True,
                    }
            current_numeric = current_authoring_draft.payload.get("numeric")
            values = current_numeric.get("values") if isinstance(current_numeric, Mapping) else None
            current_numeric_ids = {
                item.get("authoring_id")
                for item in values or []
                if isinstance(item, Mapping) and isinstance(item.get("authoring_id"), str)
            }
            current_numeric_entries = {
                item["authoring_id"]: item
                for item in values or []
                if isinstance(item, Mapping) and isinstance(item.get("authoring_id"), str)
            }
            constellations = current_numeric.get("constellations", []) if isinstance(current_numeric, Mapping) else []
            current_constellation_ids = {
                item.get("id")
                for item in constellations
                if isinstance(item, Mapping) and isinstance(item.get("id"), str)
            }
            if candidate_parent_attempt_id is not None:
                parent_candidate = _pending_constellation_proposal_candidate(
                    current.audits,
                    candidate_parent_attempt_id,
                    target_constellation_id,
                )
                if parent_candidate is None:
                    raise _conflict_error("待审命座不存在、已结束或该项已处理；没有调用模型。")
                _, _, candidate_parent_item = parent_candidate
                current_constellation_ids.add(target_constellation_id)
            if not current_constellation_ids:
                stage_c = current_authoring_draft.payload.get("stage_c_proposal")
                stage_c_constellations = stage_c.get("constellations", []) if isinstance(stage_c, Mapping) else []
                current_constellation_ids = {
                    item.get("id")
                    for item in stage_c_constellations
                    if isinstance(item, Mapping) and isinstance(item.get("id"), str)
                }
            plan = draft["completion_plan"]
            if redesign_existing and proposal_scope == "numbers" and not current_numeric_ids:
                raise WebApplicationError(
                    "COMBAT_AUTHORING_NUMERIC_REDESIGN_REQUIRES_VALUES",
                    "当前草稿没有已保存的数值参数可供重设计；没有发起模型调用。",
                    status_code=409,
                    stage="numeric_values",
                    retryable=False,
                    details={"reason_code": "NO_SAVED_NUMERIC_VALUES"},
                )
            if proposal_scope == "constellations" and not plan["needs_constellations"] and not redesign_existing:
                raise WebApplicationError(
                    "COMBAT_AUTHORING_CONSTELLATIONS_ALREADY_COMPLETE",
                    "C1–C6 已完整；没有发起新的模型调用。",
                    status_code=409,
                    stage="constellations",
                    retryable=False,
                    details={"reason_code": "NO_MISSING_CONSTELLATIONS"},
                )
            if proposal_scope == "numbers" and plan["needs_constellations"]:
                raise WebApplicationError(
                    "COMBAT_AUTHORING_CONSTELLATIONS_REQUIRED",
                    "请先完成并保存 C1–C6，再开始数值设计；没有发起模型调用。",
                    status_code=409,
                    stage="constellations",
                    retryable=False,
                    details={"reason_code": "CONSTELLATIONS_NOT_COMPLETE"},
                )
            if proposal_scope == "numbers" and not plan["needs_numeric_values"] and not redesign_existing:
                raise WebApplicationError(
                    "COMBAT_AUTHORING_NUMERIC_ALREADY_COMPLETE",
                    "数值参数和已声明成长曲线已完整；没有发起新的模型调用。",
                    status_code=409,
                    stage="numeric_values",
                    retryable=False,
                    details={"reason_code": "NO_MISSING_NUMERIC_CONTENT"},
                )
            if is_numeric_target_repair:
                current_repair_catalog = build_authoring_numeric_catalog(
                    CombatAuthoringDraftV1.model_validate(current_authoring_draft.payload), current.audits,
                )
                current_repair_target = current_repair_catalog.targets.get(repair_target_id)
                if current_repair_target is None or not current_repair_target.get("eligible", True):
                    raise _conflict_error("该机制作用点已变化或不再允许数值化；没有调用模型。")

                if repair_source_attempt_id is not None:
                    source_audit = next((
                        item for item in current.audits
                        if isinstance(item, Mapping) and item.get("attempt_id") == repair_source_attempt_id
                    ), None)
                    if (
                        source_audit is None
                        or source_audit.get("stage") != "authoring_numeric"
                        or source_audit.get("proposal_rejected") is True
                        or source_audit.get("proposal_applied") is True
                        or source_audit.get("proposal_resolved") is True
                        or source_audit.get("proposal_superseded") is True
                        or not isinstance(source_audit.get("proposal_payload"), Mapping)
                    ):
                        raise _conflict_error("原数值提案已处理或无法读取；请刷新后再修复。没有调用模型。")
                    source_values = source_audit["proposal_payload"].get("values", [])
                    source_candidates = [
                        entry for entry in source_values
                        if isinstance(entry, Mapping)
                        and (repair_source_authoring_id is None or entry.get("authoring_id") == repair_source_authoring_id)
                    ]
                    repair_source_values = [copy.deepcopy(dict(entry)) for entry in source_candidates]
                    if repair_source_authoring_id is not None and not source_candidates:
                        raise _conflict_error("选择的待审参数已不在当前提案中；没有调用模型。")
                    matching_candidates = []
                    for source_entry in source_candidates:
                        try:
                            candidate_numeric = CombatAuthoringNumericIRV1.model_validate({
                                "values": [source_entry], "constellations": [], "rotations": [],
                            })
                            bound_candidate, candidate_issues, _ = _numeric_target_repair_validation(
                                CombatAuthoringDraftV1.model_validate(current_authoring_draft.payload),
                                candidate_numeric,
                                current.audits,
                                repair_target_id,
                            )
                        except ValidationError:
                            continue
                        if not candidate_issues and bound_candidate.values[0].target_id == repair_target_id:
                            matching_candidates.append(bound_candidate.values[0])

                    if len(matching_candidates) > 1 and repair_source_authoring_id is None:
                        raise WebApplicationError(
                            "COMBAT_NUMERIC_REPAIR_ASSOCIATION_REQUIRED",
                            "待审提案中有多个参数可以对应此作用点；请选择要复用的参数。没有调用模型。",
                            status_code=409,
                            stage="numeric_values",
                            retryable=False,
                            details={
                                "repair_target_id": repair_target_id,
                                "repair_candidates": [
                                    {"authoring_id": item.authoring_id, "label": item.label, "value": str(item.value), "unit": item.unit}
                                    for item in matching_candidates
                                ],
                                "provider_call_count": 0,
                            },
                        )
                    if len(matching_candidates) == 1:
                        reused_entry = matching_candidates[0]
                        target_authoring_id = reused_entry.authoring_id
                        scoped_numeric = CombatAuthoringNumericIRV1(values=[reused_entry])
                        repair_attempt_id = uuid4().hex
                        repair_audit = {
                            "stage": "authoring_numeric",
                            "attempt_id": repair_attempt_id,
                            "attempt_kind": "USER_NUMERIC_TARGET_REPAIR_REUSE",
                            "attempt_state": "COMPLETED",
                            "provider_call_status": "NOT_REQUIRED",
                            "outcome": "SUCCEEDED",
                            "proposal_scope": "numbers",
                            "target_authoring_id": reused_entry.authoring_id,
                            "repair_target_id": repair_target_id,
                            "repair_source_attempt_id": repair_source_attempt_id,
                            "expected_revision": current_authoring_draft.revision,
                            "numeric_target_catalog_digest": current_repair_catalog.digest,
                            "numeric_validation_passed": True,
                            "proposal_payload": scoped_numeric.model_dump(mode="json"),
                            "proposal_before_payload": {
                                "values": [copy.deepcopy(current_numeric_entries[reused_entry.authoring_id])]
                                if reused_entry.authoring_id in current_numeric_entries else [],
                                "constellations": [],
                                "rotations": [],
                            },
                            "proposal_design_basis": source_audit.get("proposal_design_basis"),
                        }
                        updated_audits = [*current.audits, repair_audit]
                        unit.combat_skillkit_generation_runs.update(
                            run_id,
                            expected_revision=current.revision,
                            audits=updated_audits,
                        )
                        return {
                            "attempt_id": repair_attempt_id,
                            "expected_revision": current_authoring_draft.revision,
                            "target_authoring_id": reused_entry.authoring_id,
                            "target_constellation_id": None,
                            "proposal_scope": "numbers",
                            "redesign_existing": False,
                            "completion_only": False,
                            "repair_target_id": repair_target_id,
                            "repair_source_attempt_id": repair_source_attempt_id,
                            "numeric": scoped_numeric.model_dump(mode="json"),
                            "numeric_target_catalog_digest": current_repair_catalog.digest,
                            "validation_issues": [],
                            "provider_call_count": 0,
                            "reused_existing_proposal": True,
                            "compatibility_status": "CURRENT",
                            "mapping_status": "MAPPED",
                            "status": "REVIEW_REQUIRED",
                        }

                target_authoring_id = repair_target_id

            if target_authoring_id is not None and target_authoring_id not in current_numeric_ids and not is_numeric_target_repair:
                raise _conflict_error("当前草稿中没有这个数值参数；为避免生成未绑定 ID，未调用 Provider。")
            if target_constellation_id is not None and target_constellation_id not in current_constellation_ids:
                raise _conflict_error("当前草稿中没有这个命座；为避免生成未绑定内容，未调用 Provider。")

            reusable_proposal = (
                None
                if candidate_parent_attempt_id is not None
                else _pending_authoring_numeric_proposal(current.audits, draft, proposal_scope)
            )
            if reusable_proposal is not None and not completion_only and allow_unapplied_retry:
                reusable_proposal = None
            prior_unapplied_attempt = any(
                isinstance(item, Mapping)
                and item.get("stage") == "authoring_numeric"
                and item.get("proposal_scope", "all") == proposal_scope
                and item.get("proposal_rejected") is not True
                and item.get("proposal_resolved") is not True
                and (
                    item.get("attempt_state") == "INTERRUPTED_UNKNOWN"
                    or (
                        item.get("attempt_state") == "COMPLETED"
                        and item.get("outcome") == "SUCCEEDED"
                        and not item.get("proposal_applied")
                    )
                )
                for item in current.audits
            )
            if reusable_proposal is None and completion_only and not draft["completion_plan"]["needs_numeric"]:
                raise WebApplicationError(
                    "COMBAT_AUTHORING_NUMERIC_ALREADY_COMPLETE",
                    "当前草稿的数值、已声明成长曲线和 C1–C6 已完整；没有发起新的模型调用。",
                    status_code=409,
                    stage="numeric_constellations",
                    retryable=False,
                    details={"reason_code": "NO_MISSING_NUMERIC_CONTENT"},
                )
            if reusable_proposal is None and draft["completion_plan"]["needs_numeric"] and prior_unapplied_attempt and not allow_unapplied_retry:
                raise WebApplicationError(
                    "COMBAT_AUTHORING_UNAPPLIED_PROPOSAL_REQUIRES_CONSENT",
                    "上次数值请求的提案未保存，或中断时调用结果未知。再次请求前需要明确授权。",
                    status_code=409,
                    stage="numeric_constellations",
                    retryable=False,
                    details={"reason_code": "UNAPPLIED_OR_UNKNOWN_NUMERIC_PROPOSAL"},
                )
            if reusable_proposal is None:
                audits = copy.deepcopy(current.audits)
                if is_numeric_target_repair:
                    attempt_kind = "USER_NUMERIC_TARGET_REPAIR"
                elif redesign_existing and proposal_scope == "numbers":
                    attempt_kind = "USER_NUMERIC_REDESIGN"
                elif redesign_existing:
                    attempt_kind = "USER_CONSTELLATION_REDESIGN"
                elif proposal_scope == "constellations":
                    attempt_kind = "USER_CONSTELLATION_PROPOSAL"
                else:
                    attempt_kind = "USER_NUMERIC_PROPOSAL"
                audits.append({"stage": "authoring_numeric", "proposal_scope": "numbers" if is_numeric_target_repair else proposal_scope, "redesign_existing": redesign_existing, "target_authoring_id": target_authoring_id, "target_constellation_id": target_constellation_id, "repair_target_id": repair_target_id, "repair_source_attempt_id": repair_source_attempt_id, "candidate_parent_attempt_id": candidate_parent_attempt_id, "candidate_parent_base_effect": candidate_parent_item.effect if candidate_parent_item is not None else None, "expected_revision": draft["revision"], "completion_only": completion_only, "attempt_id": attempt_id, "attempt_kind": "USER_CONSTELLATION_MECHANIC_REDESIGN" if candidate_parent_attempt_id is not None else attempt_kind, "attempt_state": "STARTING", "provider_call_status": "UNKNOWN", "outcome": "UNKNOWN", "creative_context_trace": context_trace})
                unit.combat_skillkit_generation_runs.update(run_id, expected_revision=current.revision, audits=audits)

        if reusable_proposal is not None:
            return {
                "attempt_id": reusable_proposal["attempt_id"],
                "expected_revision": reusable_proposal["expected_revision"],
                "target_authoring_id": reusable_proposal["target_authoring_id"],
                "target_constellation_id": reusable_proposal["target_constellation_id"],
                "proposal_scope": reusable_proposal["proposal_scope"],
                "redesign_existing": reusable_proposal["redesign_existing"],
                "completion_only": reusable_proposal["completion_only"],
                "numeric": reusable_proposal["numeric"],
                "provider_call_count": 0,
                "reused_existing_proposal": True,
                "compatibility_status": reusable_proposal["compatibility_status"],
                "mapping_status": reusable_proposal["mapping_status"],
                "status": reusable_proposal["status"],
                "constellation_items": reusable_proposal.get("constellation_items", []),
                "constellation_resolutions": reusable_proposal.get("constellation_resolutions", {}),
                "design_basis_status": reusable_proposal.get("design_basis_status", "NOT_PROVIDED"),
                "design_basis": reusable_proposal.get("design_basis"),
                "mechanism_explanations": reusable_proposal.get("mechanism_explanations", {}),
                "overall_assessment": reusable_proposal.get("overall_assessment"),
            }

        provider = self._provider_configuration()
        model = self._build_model(provider)
        is_pending_candidate_mechanic_redesign = candidate_parent_attempt_id is not None
        numeric_coverage_contract = _authoring_numeric_coverage_contract(
            CombatAuthoringDraftV1.model_validate(draft["draft"])
        )
        reference_catalog = build_authoring_numeric_catalog(
            CombatAuthoringDraftV1.model_validate(draft["draft"]), run.audits,
        )
        numeric_coverage_contract = _authoring_numeric_coverage_contract(CombatAuthoringDraftV1.model_validate(draft["draft"]), reference_catalog)
        reference_digest = hashlib.sha256(json.dumps(draft["draft"], sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        reference_repair_source = None
        reference_repair_context = None
        reference_repair_locked_ids: set[str] = set()
        reference_repair_design_basis: dict[str, Any] | None = None
        # Preserve the UI's existing one-call budget. A new user-authorized retry
        # can repair the prior encrypted response, rather than regenerating its valid numbers.
        if proposal_scope == "numbers" and allow_unapplied_retry and self.response_artifact_store is not None:
            for previous in reversed(run.audits):
                if not isinstance(previous, Mapping) or previous.get("stage") != "authoring_numeric":
                    continue
                if previous.get("proposal_scope") != "numbers":
                    continue
                same_snapshot = previous.get("numeric_reference_source_digest") == reference_digest or (
                    previous.get("reason_code") == "AUTHORING_NUMERIC_ID_SCOPE_INVALID"
                    and previous.get("expected_revision") == draft["revision"]
                )
                if previous.get("reason_code") in {"NUMERIC_REFERENCE_INVALID", "AUTHORING_NUMERIC_ID_SCOPE_INVALID", "NUMERIC_COVERAGE_INCOMPLETE"} and same_snapshot:
                    try:
                        artifact = self.response_artifact_store.load(previous["diagnostic_artifact_id"], expected_run_id=run_id, preserve_expired=True)
                        original = artifact.get("structured_output") or json.loads(artifact["raw_response"])
                        if isinstance(original, Mapping) and original.get("schema_version") == COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2:
                            original_v2 = CombatAuthoringNumericProposalIRV2.model_validate(original)
                            reference_repair_source = original_v2.numeric_ir()
                            reference_repair_design_basis = original_v2.design_basis.model_dump(mode="json")
                        else:
                            reference_repair_source = CombatAuthoringNumericIRV1.model_validate(original)
                        partial, failures = reference_catalog.resolve(reference_repair_source)
                        failed_ids = {item["authoring_id"] for item in failures}
                        reference_repair_source = partial
                        reference_repair_locked_ids = {entry.authoring_id for entry in partial.values} - failed_ids
                        reference_repair_context = {"source_attempt_id": previous["attempt_id"], "field_errors": failures,
                            "repair_entries": [entry.model_dump(mode="json") for entry in partial.values if entry.authoring_id in failed_ids],
                            "locked_entries": [entry.model_dump(mode="json") for entry in partial.values if entry.authoring_id not in failed_ids],
                            "missing_targets": [target for key, target in reference_catalog.targets.items() if target.get("eligible", True) and target.get("required") and key not in {entry.target_id for entry in partial.values}],
                            "locked_design_basis": reference_repair_design_basis,
                            "instruction": "修正 repair_entries 的目标引用，其他条目原样保留。原有参数 ID、名称、单位、数值、成长不可修改。可以为修正后仍未覆盖的 required 目标新增参数；目录无法表达的项目应保留错误，不伪造目标。"}
                    except (StageResponseArtifactError, ValidationError, ValueError, KeyError):
                        self._finish_authoring_skill_attempt(run_id, attempt_id, {"outcome": "FAILED", "provider_call_status": "NOT_STARTED", "reason_code": "NUMERIC_REFERENCE_REPAIR_SOURCE_UNAVAILABLE"})
                        raise WebApplicationError("COMBAT_NUMERIC_REPAIR_SOURCE_UNAVAILABLE", "上次参数响应暂时无法读取，未重新生成或调用模型；草稿未修改。", status_code=409, stage="numeric_constellations", retryable=False) from None
                break
        scope_instruction = (
            (
                f"仅为当前目标 {repair_target_id} 生成一个数值参数；authoring_id 与 target_id 都必须逐字等于该目录 key，"
                "必须只返回这一项，不要重新生成、覆盖或重复其他数值；使用目录提供的合法单位和成长规则。"
                if is_numeric_target_repair
                else f"只修改 authoring_id={target_authoring_id}，values 仅返回这一项，constellations 与 rotations 必须为空。"
            )
            if target_authoring_id is not None else
            (
                "只为 C3 提供符合角色人设和整组六命座风格的名称；不要提出或修改 C3 效果、等级规则、资源或战斗机制，程序会组装固定效果。"
                if target_constellation_id == "C3"
                else (
                    f"仅重新设计待审 {target_constellation_id} 的 effect；保留当前名称“{candidate_parent_item.name}”，"
                    "不要修改稳定 ID、其他命座、技能或数值。"
                    if is_pending_candidate_mechanic_redesign
                    else f"只修改命座 {target_constellation_id}，上下文仅包含此命座和当前技能组；不得把其他命座当作模板。"
                )
            ) + " constellations 仅返回这一项，values 与 rotations 必须为空。"
            if target_constellation_id is not None else
            "基于角色资料、用户需求、当前已保存技能和固定战斗规则，独立创作一套新的 C1–C6。旧命座提案未进入本次上下文，不要复用历史 AI 术语、效果或设计理由。C3 是固定技能等级强化槽，参与整组命名协调但只返回名称，效果由程序组装；C1、C2、C4、C5、C6 分别设计机制与效果。values 和 rotations 必须为空，六项均需名称，除 C3 外均需效果。"
            if proposal_scope == "constellations" and redesign_existing else
            "只创作 C1–C6 命座机制，values 和 rotations 必须为空；六个命座均要有名称与效果。"
            if proposal_scope == "constellations" else
            "重设计已保存数值方案：values 必须按 existing_authoring_ids 每个 ID 恰好返回一项，不得遗漏或重复；可为目录中尚未覆盖的真实作用点新增参数。已有参数保留 label、unit、关联机制含义；constellations 和 rotations 必须为空。"
            if proposal_scope == "numbers" and redesign_existing else
            "只设计技能和已确定命座的数值及成长，constellations 和 rotations 必须为空。"
            if proposal_scope == "numbers" else
            "设计草稿所需数值与六命座；允许返回已完成的条目。"
        )
        if completion_only:
            scope_instruction = (
                "只补全草稿中缺失的数值成长曲线与缺失命座。完整且已有的数值、成长曲线和命座必须原样保留；"
                "不得因提案包含已有条目而要求覆盖它们。"
            )
        design_basis_contract = (
            "必须提供 design_basis：summary、role_assessment、relative_strength_assessment、resource_loop_assessment、output_contribution_assessment、growth_assessment、constellation_assessment、balance_risks、calculation_limits；"
            "parameter_rationales 必须与每个返回数值 authoring_id 一一对应，逐项填写 purpose、role_fit、relative_strength、growth_basis、rotation_impact、balance_risk。"
            "每个理由字段写一句短句；总体每栏尽量简短。说明数值目的、角色定位、同组相对强度、等级成长依据、循环影响和平衡风险；无法从已保存设计确定时明确写出证据不足。"
            "这些是待人审核的设计假设，不是已验证平衡结论。只有机制目录和可执行循环证据足够时才提供定量伤害占比；否则写明无法计算，禁止编造 DPS、占比或平衡结论。"
            if numeric_response_format == COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2
            else ""
        )
        numeric_system_contract = (
            f"只输出 {numeric_response_format}。根据已有草稿设计数值与 C1–C6；"
            "authoring_id 是稳定的小写标识，保留已有标识；C1–C6 的数值使用对应 c1_ 至 c6_ 前缀。"
            "新建参数的 label 必须使用简洁的策划可读中文名称，不要把字段键、Python/Runtime 标识或 JSON 路径当作显示名；已有参数 label 必须原样保留。"
            + ("只针对指定修复目标返回一个值；不得返回或改写其他已有数值。" if is_numeric_target_repair else "已有数值 ID 必须保留；缺少参数时只可新增与 required_numeric_coverage 中当前动作、定时状态、资源容量或命座效果对应的 ID，不能补造无关参数。")
            + "每个新参数必须填写 target_id，逐字复制 mechanism_reference_catalog.targets 的 key；authoring_id 是参数自身身份，不是技能或状态引用。"
            + "允许为真实机制新建参数，不限于 existing_authoring_ids；unit 必须取该目标 allowed_units，不得凭名称推断对象。"
            + "目录列出真实动作、资源和状态的来源与关系；AUTHORING_ONLY 表示设计作用点，不证明 Runtime 支持。目录缺少作用点时明确失败，不编造对象。"
            + ("本次局部修复只覆盖 repair_target_id；若目录缺少目标或标记为 GAP，明确失败，不补造机制或其他数值。" if is_numeric_target_repair else "按 required_numeric_coverage.required_target_ids 逐一覆盖；固定机制值不得改写，不要求描述性或动态全部消耗规则生成参数。按 growth_policy 决定成长；不为 FIXED 目标添加等级倍率。unresolved_targets 是 GAP，禁止引用。")
            + "命座参数只允许对应已保存的 C1–C6；C3 固定技能等级提升不生成数值倍率。不能编造机制验证证据。"
            + "value 表示基础值；level_12 是基础最高等级、level_15 是三命有效最高等级的设计值；"
            + "均为待审核提案，不覆盖正式成长数据。人物设定可用于命座主题和效果表达，但不得改变数值计算、参数 ID、成长公式或机制边界。"
            + ("完整数值重设计必须包含所有现有 ID，并保留标签与单位；新增参数只能绑定目录内已有机制，不能借数值设计扩展机制。" if proposal_scope == "numbers" and redesign_existing else "")
            + ("本次是已保存失败响应的定向修复：遵守 reference_repair，已有全部参数的数值、单位、成长和名称冻结，只修 target_id，并补齐修复后仍缺少的 required 目标。" if reference_repair_source is not None else "")
            + (f"本次是用户主动发起的单作用点修复：目标 {repair_target_id}；只生成一个参数，authoring_id 必须等于该目标 key，不得修改其他数值或机制。" if is_numeric_target_repair else "")
            + design_basis_contract
            + f"{scope_instruction}"
        )
        prompt = AgentPrompt(
            system_contract=_with_combat_generation_quality_contract(numeric_system_contract),
            character=_combat_designer_character_view(run.character_id, run.base_kit["display_name"]),
            runtime=_combat_designer_runtime_view(),
            messages=(ConversationMessage("user", (
                f"只为当前技能机制作用点 {repair_target_id} 设计一个数值参数。仅返回目标 key={repair_target_id} 的单项结果，不重做整套数值，不修改其他技能、命座或已保存参数。"
                if is_numeric_target_repair else
                (
                    "仅为 C3 提供一个符合人设与整组命名风格的名称；C3 效果由程序固定组装。"
                    if target_constellation_id == "C3"
                    else (
                        f"仅重新设计待审 {target_constellation_id} 的机制效果；保留当前名称“{candidate_parent_item.name}”，"
                        "其他命座、已保存技能和数值完全不改。只返回这一项。"
                        if is_pending_candidate_mechanic_redesign
                        else f"仅重新设计 {target_constellation_id}，参考当前角色和技能组，只返回这一项；不要改动其他命座、技能或数值。"
                    )
                )
                if target_constellation_id is not None else
                "基于当前人物和已保存技能独立重新设计一套完整 C1–C6；C3 固定为技能等级强化槽，只提供名称并与全组命名协调；C1、C2、C4、C5、C6 分别设计机制和效果。仅返回命座，不改技能和数值，旧命座文本不作为创作依据。"
                if proposal_scope == "constellations" and redesign_existing else
                "按当前创作草稿设计 C1–C6，先定义机制并保留技能设计。"
                if proposal_scope == "constellations" else
                "重新设计当前已保存的数值方案。保留全部现有参数 ID、名称、单位和机制，可补齐目录中尚未数值化的真实作用点；不删除参数，不修改技能、C1–C6、触发条件或效果。"
                if proposal_scope == "numbers" and redesign_existing else
                "按已保存的技能和 C1–C6 设计数值与成长，保留全部机制设计。"
                if proposal_scope == "numbers" else
                "按当前创作草稿提出数值和命座，保留原有技能设计。"
            )),),
            available_tools=(), session_id=f"combat-designer-{run_id}-numeric-authoring", turn_number=1,
            response_format=numeric_response_format,
            invocation_purpose=(
                "combat_skillkit_numeric_authoring"
                if is_numeric_target_repair
                else "combat_skillkit_constellation_authoring"
                if proposal_scope == "constellations"
                else "combat_skillkit_numeric_authoring"
                if proposal_scope == "numbers"
                else "combat_skillkit_numeric_constellations"
            ),
            max_output_tokens=COMPACT_OUTPUT_TOKEN_BUDGETS["numeric_constellations"],
            authoring_payload={
                "brief": run.brief,
                "instruction": instruction,
                "character_creative_context": creative_context,
                "target_authoring_id": target_authoring_id,
                "repair_target_id": repair_target_id,
                "repair_source_attempt_id": repair_source_attempt_id,
                "repair_source_values": repair_source_values,
                "target_constellation_id": target_constellation_id,
                "proposal_scope": "numbers" if is_numeric_target_repair else proposal_scope,
                "redesign_existing": redesign_existing,
                "candidate_parent_attempt_id": candidate_parent_attempt_id,
                "candidate_mechanic_edit": (
                    {
                        "preserve_name": candidate_parent_item.name,
                        "preserve_all_other_candidates": True,
                        "effect_only": True,
                    }
                    if candidate_parent_item is not None
                    else None
                ),
                "existing_authoring_ids": sorted(current_numeric_ids),
                "available_constellation_ids": sorted(current_constellation_ids),
                "required_numeric_coverage": numeric_coverage_contract,
                "mechanism_reference_catalog": reference_catalog.prompt_value(),
                "reference_repair": reference_repair_context,
                "existing_draft": _authoring_constellation_context_draft(
                    draft["draft"],
                    target_constellation_id=target_constellation_id,
                    redesign_existing=redesign_existing,
                    completion_only=completion_only,
                    proposal_constellation=(
                        candidate_parent_item.model_dump(mode="json")
                        if candidate_parent_item is not None
                        else None
                    ),
                ),
            },
        )
        turn = None
        proposal = None
        design_basis = None
        try:
            with default_invocation_context(budget_seconds=90.0):
                turn = model.generate(prompt)
            if numeric_response_format == COMBAT_AUTHORING_NUMERIC_PROPOSAL_IR_V2:
                proposal_response = CombatAuthoringNumericProposalIRV2.model_validate(turn.structured_output)
                proposal = proposal_response.numeric_ir()
                design_basis = proposal_response.design_basis.model_dump(mode="json")
                if reference_repair_design_basis:
                    old_rationales = {
                        item["authoring_id"]: item
                        for item in reference_repair_design_basis.get("parameter_rationales", [])
                        if isinstance(item, Mapping) and isinstance(item.get("authoring_id"), str)
                    }
                    design_basis["parameter_rationales"] = [
                        old_rationales.get(item["authoring_id"], item)
                        for item in design_basis["parameter_rationales"]
                    ]
            else:
                proposal = CombatAuthoringNumericIRV1.model_validate(turn.structured_output)
            if reference_repair_source is not None:
                proposal = merge_reference_repair(reference_repair_source, proposal, locked_ids=reference_repair_locked_ids,
                    missing_targets={key for key, target in reference_catalog.targets.items() if target.get("eligible", True) and target.get("required")})
            proposal, reference_errors = reference_catalog.resolve(proposal)
            if reference_errors:
                raise _AuthoringNumericProposalError(
                    "NUMERIC_REFERENCE_INVALID",
                    "数值参数缺少明确机制引用或单位不匹配；草稿未修改。请查看具体参数及字段诊断。",
                    details={"field_errors": reference_errors, "capability_gaps": reference_catalog.gaps},
                )
            proposal = _authoring_numeric_with_fixed_constellation_structure(
                proposal,
                include_r=draft["draft"].get("r_status") == "DEFINED",
            )
            if is_numeric_target_repair:
                if proposal.constellations or proposal.rotations:
                    raise _AuthoringNumericProposalError(
                        "NUMERIC_REPAIR_SCOPE_INVALID",
                        "局部数值修复返回了无关命座或输出循环；没有修改草稿。",
                    )
                proposal, repair_issues, reference_catalog = _numeric_target_repair_validation(
                    CombatAuthoringDraftV1.model_validate(draft["draft"]),
                    proposal,
                    run.audits,
                    repair_target_id,
                )
                if repair_issues:
                    raise _AuthoringNumericProposalError(
                        "NUMERIC_TARGET_REPAIR_INVALID",
                        "局部数值建议仍无法安全关联到指定机制；草稿未修改。请查看具体问题。",
                        details={"field_errors": repair_issues, "repair_target_id": repair_target_id},
                    )
            else:
                proposal = reference_catalog.expand(proposal, draft["draft"].get("standard_growth_curve"))
            if any(
                not item.name.strip() or (item.id != "C3" and not item.effect.strip())
                for item in proposal.constellations
            ):
                raise ValueError("constellation proposals require names and non-C3 effects")
            if proposal_scope == "constellations" and (
                proposal.values
                or proposal.rotations
                or {item.id for item in proposal.constellations} != {f"C{index}" for index in range(1, 7)}
            ):
                raise ValueError("constellation response must contain only C1-C6")
            if proposal_scope == "constellations":
                proposal = proposal.model_copy(
                    update={
                        "constellations": sorted(
                            proposal.constellations,
                            key=lambda item: int(item.id[1:]),
                        )
                    }
                )
            if proposal_scope == "numbers" and (proposal.constellations or proposal.rotations):
                raise _AuthoringNumericProposalError(
                    "NUMERIC_SCOPE_MISMATCH",
                    "AI 返回了数值范围以外的命座或输出循环；数值提案未应用，草稿未修改。",
                )
            if proposal_scope == "numbers" and not proposal.values:
                raise _AuthoringNumericProposalError(
                    "NUMERIC_VALUES_EMPTY",
                    "AI 没有返回任何数值参数；数值提案未应用，草稿未修改。",
                )
            if proposal_scope == "numbers" and redesign_existing:
                proposed_numeric_ids = {item.authoring_id for item in proposal.values}
                if not current_numeric_ids.issubset(proposed_numeric_ids) or len(proposal.values) != len(proposed_numeric_ids):
                    raise ValueError("numeric redesign must retain every existing authoring_id exactly once")
                if any(
                    item.label != current_numeric_entries[item.authoring_id].get("label")
                    or item.unit != current_numeric_entries[item.authoring_id].get("unit")
                    for item in proposal.values if item.authoring_id in current_numeric_entries
                ):
                    raise ValueError("numeric redesign must preserve each existing label and unit")
            if target_authoring_id is not None and (
                {item.authoring_id for item in proposal.values} != {target_authoring_id}
                or proposal.constellations
            ):
                raise ValueError("numeric response escaped its requested value scope")
            if target_constellation_id is not None and (
                proposal.values or [item.id for item in proposal.constellations] != [target_constellation_id]
            ):
                raise ValueError("numeric response escaped its requested constellation scope")
            # Exact mechanism references above replace prefix-based scope guesses.
            if proposal_scope == "numbers":
                coverage_issues = _authoring_numeric_coverage_issues(
                    CombatAuthoringDraftV1.model_validate(draft["draft"]),
                    proposed_numeric=proposal,
                    reference_catalog=reference_catalog,
                    include_definition_gaps=True,
                )
                if coverage_issues:
                    raise _AuthoringNumericProposalError(
                        "NUMERIC_COVERAGE_INCOMPLETE",
                        "数值提案没有覆盖当前技能或命座的全部数值需求；草稿未修改。请查看缺失的关联参数。",
                        details={
                            "missing_fields": [item["field_path"] for item in coverage_issues],
                            "missing_requirements": [item["message"] for item in coverage_issues],
                        },
                    )
        except Exception as error:
            artifact = self._save_stage_response_artifact(run, "numeric_constellations", numeric_response_format, structured_output=getattr(turn, "structured_output", None), raw_response=getattr(turn, "text", None) if turn is not None else getattr(error, "private_raw_response", None))
            validation_reason = _authoring_numeric_error_code(error)
            error_details = error.safe_details if isinstance(error, _AuthoringNumericProposalError) else {}
            failed_body = {}
            if (proposal_scope == 'numbers' or is_numeric_target_repair) and proposal is not None and not proposal.constellations and not proposal.rotations:
                if is_numeric_target_repair:
                    reviewed, issues, _ = _numeric_target_repair_validation(
                        CombatAuthoringDraftV1.model_validate(draft['draft']), proposal, run.audits, repair_target_id,
                    )
                else:
                    reviewed, issues, _ = _numeric_review_validation(CombatAuthoringDraftV1.model_validate(draft['draft']), proposal, run.audits)
                failed_body = {'proposal_payload': reviewed.model_dump(mode='json'), 'validation_issues': issues,
                               'proposal_before_payload': copy.deepcopy(draft['draft'].get('numeric') or {'values': [], 'constellations': [], 'rotations': []})}
                if design_basis is not None:
                    failed_body['proposal_design_basis'] = design_basis
            self._finish_authoring_skill_attempt(run_id, attempt_id, {"outcome": "FAILED", "provider_call_status": "RESPONSE_RECEIVED" if turn is not None else "UNKNOWN", "exception_type": type(error).__name__, "reason_code": validation_reason, "creative_context_trace": context_trace, "numeric_reference_source_digest": reference_digest, "field_errors": error_details.get("field_errors", []), **failed_body, **artifact})
            if failed_body:
                error_details = {**error_details, 'numeric_proposal': self.get_ai_generation_run(run_id)['authoring_numeric_proposal']}
            message = _authoring_numeric_user_message(error, validation_reason)
            raise WebApplicationError("COMBAT_AUTHORING_NUMERIC_PROPOSAL_FAILED", message, status_code=422, stage="numeric_constellations", retryable=False, details={"exception_type": type(error).__name__, "reason_code": validation_reason, "provider_call_count": 1, **error_details}) from None
        audit = _stage_invocation_audit("authoring_numeric", turn.invocation, provider=provider.route.provider_id, model=provider.route.model_id, response_contract=numeric_response_format, output_token_budget=COMPACT_OUTPUT_TOKEN_BUDGETS["numeric_constellations"], outcome="SUCCEEDED")
        audit["creative_context_trace"] = context_trace
        audit["numeric_reference_source_digest"] = reference_digest
        audit["numeric_target_catalog_digest"] = reference_catalog.digest
        if reference_repair_context:
            audit["reference_repair_source_attempt_id"] = reference_repair_context.get("source_attempt_id")
        proposal_payload = proposal.model_dump(mode="json")
        saved_numeric = draft["draft"].get("numeric")
        if target_constellation_id and target_constellation_id != "C3":
            preserved_name = (candidate_parent_item.name if candidate_parent_item is not None
                              else _authoring_name_from_payload(draft["draft"], target_constellation_id))
            for item in proposal_payload["constellations"]:
                if item["id"] == target_constellation_id:
                    item["name"] = preserved_name
        if candidate_parent_item is not None:
            audit["proposal_before_payload"] = {
                "values": [],
                "constellations": [candidate_parent_item.model_dump(mode="json")],
                "rotations": [],
            }
        elif isinstance(saved_numeric, Mapping):
            if target_authoring_id is not None:
                before_values = [item for item in saved_numeric.get("values", []) if isinstance(item, Mapping) and item.get("authoring_id") == target_authoring_id]
                audit["proposal_before_payload"] = {"values": copy.deepcopy(before_values), "constellations": [], "rotations": []}
            elif target_constellation_id is not None:
                before_constellations = [item for item in saved_numeric.get("constellations", []) if isinstance(item, Mapping) and item.get("id") == target_constellation_id]
                audit["proposal_before_payload"] = {"values": [], "constellations": copy.deepcopy(before_constellations), "rotations": []}
            elif proposal_scope == "constellations":
                audit["proposal_before_payload"] = {"values": [], "constellations": copy.deepcopy(saved_numeric.get("constellations", [])), "rotations": []}
            elif proposal_scope == "numbers":
                audit["proposal_before_payload"] = {"values": copy.deepcopy(saved_numeric.get("values", [])), "constellations": [], "rotations": []}
            else:
                audit["proposal_before_payload"] = copy.deepcopy(dict(saved_numeric))
        else:
            audit["proposal_before_payload"] = {"values": [], "constellations": [], "rotations": []}
        audit.update({
            "target_authoring_id": target_authoring_id,
            "target_constellation_id": target_constellation_id,
            "repair_target_id": repair_target_id,
            "repair_source_attempt_id": repair_source_attempt_id,
            "candidate_parent_attempt_id": candidate_parent_attempt_id,
            "candidate_parent_base_effect": candidate_parent_item.effect if candidate_parent_item is not None else None,
            "proposal_scope": "numbers" if is_numeric_target_repair else proposal_scope,
            "redesign_existing": redesign_existing,
            "expected_revision": draft["revision"],
            "completion_only": completion_only,
            "proposal_payload": proposal_payload,
            **({"numeric_validation_passed": True} if is_numeric_target_repair else {}),
        })
        if design_basis is not None:
            audit["proposal_design_basis"] = design_basis
        self._finish_authoring_skill_attempt(run_id, attempt_id, audit)
        if candidate_parent_attempt_id is not None:
            # Generation persists a child audit only. Replacing the parent
            # candidate is a separate, explicit review decision.
            return next(item for item in self.get_ai_generation_run(run_id)[
                "authoring_constellation_modifications"
            ] if item["attempt_id"] == attempt_id)
        explanation_payload = build_authoring_numeric_explanations(
            CombatAuthoringDraftV1.model_validate(draft["draft"]),
            proposal,
            run.audits,
            design_basis=design_basis,
            catalog=reference_catalog,
        )
        constellation_items = (
            _authoring_constellation_items(
                audit,
                proposal_payload,
                run.audits,
                {"revision": draft["revision"], "draft": draft["draft"]},
            )
            if proposal.constellations
            else []
        )
        return {
            "attempt_id": attempt_id,
            "expected_revision": draft["revision"],
            "target_authoring_id": target_authoring_id,
            "target_constellation_id": target_constellation_id,
            "proposal_scope": "numbers" if is_numeric_target_repair else proposal_scope,
            "redesign_existing": redesign_existing,
            "completion_only": completion_only,
            "repair_target_id": repair_target_id,
            "repair_source_attempt_id": repair_source_attempt_id,
            "numeric": proposal_payload,
            "numeric_target_catalog_digest": reference_catalog.digest,
            "numeric_reference_gaps": reference_catalog.gaps,
            "validation_issues": [],
            "design_basis_status": explanation_payload["design_basis_status"],
            "design_basis": explanation_payload["design_basis"],
            "mechanism_explanations": explanation_payload["parameters"],
            "overall_assessment": explanation_payload["assessment"],
            "constellation_items": constellation_items,
            "provider_call_count": 1,
            "status": "REVIEW_REQUIRED",
        }

    def _apply_authoring_constellation_mechanic_candidate(
        self,
        run_id: str,
        child_attempt_id: str,
        parent_attempt_id: str,
        target_id: str,
        *,
        expected_revision: int,
    ) -> dict[str, Any]:
        """Copy only a validated AI effect into an unresolved parent proposal."""

        if target_id == "C3":
            raise _conflict_error("C3 机制固定；AI 机制重设计没有应用。")
        with PersistenceUnitOfWork(self.database_path) as unit:
            run = _get_generation_run(unit, run_id)
            draft_record = next(
                (
                    record for record in unit.combat_skillkit_drafts.list()
                    if record.schema_version == "combat_authoring_draft_v1"
                    and record.payload.get("run_id") == run_id
                ),
                None,
            )
            if draft_record is None:
                raise _request_error("创作草稿不存在。")
            if draft_record.revision != expected_revision:
                raise _conflict_error("草稿已变化；AI 机制候选保留在审计中，没有更新待审命座。")
            audits = copy.deepcopy(run.audits)
            child = next(
                (
                    item for item in audits
                    if isinstance(item, dict) and item.get("attempt_id") == child_attempt_id
                ),
                None,
            )
            if (
                child is None
                or child.get("stage") != "authoring_numeric"
                or child.get("candidate_parent_attempt_id") != parent_attempt_id
                or child.get("target_constellation_id") != target_id
                or child.get("attempt_state") != "COMPLETED"
                or child.get("outcome") != "SUCCEEDED"
                or child.get("candidate_mechanic_applied") is True
                or child.get("proposal_rejected") is True
                or child.get("expected_revision") != expected_revision
            ):
                raise _conflict_error("没有找到可应用到待审命座的 AI 机制候选。")
            parent_record = _pending_constellation_proposal_candidate(
                audits, parent_attempt_id, target_id
            )
            if parent_record is None:
                raise _conflict_error("原命座提案已处理或关闭；AI 机制没有应用。")
            parent, parent_numeric, parent_item = parent_record
            base_effect = child.get("candidate_parent_base_effect")
            if parent_item.effect != base_effect:
                raise _conflict_error("待审命座机制在 AI 重设计期间已被修改；新候选没有覆盖当前内容。")
            try:
                child_numeric = CombatAuthoringNumericIRV1.model_validate(
                    child.get("proposal_payload")
                )
            except ValidationError:
                raise _conflict_error("AI 机制候选结构已失效；待审命座没有修改。") from None
            if (
                child_numeric.values
                or child_numeric.rotations
                or len(child_numeric.constellations) != 1
                or child_numeric.constellations[0].id != target_id
                or not child_numeric.constellations[0].effect.strip()
            ):
                raise _conflict_error("AI 机制候选超出命座范围；待审命座没有修改。")
            updated_item = parent_item.model_copy(update={
                "effect": child_numeric.constellations[0].effect,
            })
            updated_item = _authoring_constellation_with_fixed_structure(
                updated_item,
                include_r=draft_record.payload.get("r_status") == "DEFINED",
            )
            rule_issues = _authoring_constellation_rule_issues(
                updated_item.model_dump(mode="json"),
                include_r=draft_record.payload.get("r_status") == "DEFINED",
            )
            if rule_issues:
                raise WebApplicationError(
                    "COMBAT_CONSTELLATION_PROPOSAL_RULE_INVALID",
                    "AI 机制候选违反命座固定规则；当前待审内容未改变。",
                    status_code=422,
                    stage="authoring_numeric",
                    retryable=False,
                    details={"issues": rule_issues},
                )

            updated_numeric = parent_numeric.model_copy(update={
                "constellations": [
                    updated_item if item.id == target_id else item
                    for item in parent_numeric.constellations
                ],
            })
            parent["proposal_payload"] = updated_numeric.model_dump(mode="json")
            edits = parent.get("constellation_edits")
            edits = list(edits) if isinstance(edits, list) else []
            edits.append({
                "target_id": target_id,
                "before": parent_item.model_dump(mode="json"),
                "after": updated_item.model_dump(mode="json"),
                "edited_fields": ["effect"],
                "source": "ai_mechanic_redesign",
                "child_attempt_id": child_attempt_id,
                "at": datetime.now(timezone.utc).isoformat(),
            })
            parent["constellation_edits"] = edits
            child["candidate_mechanic_applied"] = True
            child["proposal_resolved"] = True
            child["candidate_mechanic_applied_at"] = datetime.now(timezone.utc).isoformat()
            try:
                unit.combat_skillkit_generation_runs.update(
                    run_id,
                    expected_revision=run.revision,
                    audits=audits,
                )
            except PersistenceWriteConflictError:
                raise _conflict_error("提案记录刚刚更新；AI 机制没有覆盖当前候选。") from None

        refreshed = self.get_ai_generation_run(run_id)
        pending = refreshed.get("authoring_numeric_proposal")
        if not isinstance(pending, Mapping) or pending.get("attempt_id") != parent_attempt_id:
            raise _conflict_error("AI 机制已记录，但原命座提案当前不可恢复；请刷新任务。")
        return {
            **dict(pending),
            "provider_call_count": 1,
            "mechanic_redesign_attempt_id": child_attempt_id,
        }

    def review_authoring_constellation_mechanic(
        self, run_id: str, attempt_id: str, payload: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Review a persisted child modification without accepting its parent mechanism."""

        expected_revision = payload.get("expected_revision")
        decision = payload.get("decision")
        if isinstance(expected_revision, bool) or not isinstance(expected_revision, int):
            raise _request_error("expected_revision 必须是整数。")
        if decision not in {"APPLY", "REJECT"}:
            raise _request_error("请选择接受或拒绝修改。")
        run = self.get_ai_generation_run(run_id)
        modification = next((item for item in run["authoring_constellation_modifications"]
                             if item["attempt_id"] == attempt_id), None)
        if modification is None:
            raise _conflict_error("机制修改提案不存在或已处理；原内容未改变。")
        snapshot = self.get_authoring_draft(run_id)
        if snapshot is None or snapshot["revision"] != expected_revision:
            raise _conflict_error("草稿修订已变化；修改提案仍保留，请重新载入后审阅。")
        if decision == "APPLY":
            self._apply_authoring_constellation_mechanic_candidate(
                run_id, attempt_id, modification["parent_attempt_id"],
                modification["target_id"], expected_revision=expected_revision,
            )
        else:
            self.reject_authoring_proposal(run_id, attempt_id)
        return {"draft": self.get_authoring_draft(run_id),
                "generation_run": self.get_ai_generation_run(run_id)}

    def resolve_authoring_constellation_proposal(
        self,
        run_id: str,
        attempt_id: str,
        payload: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Apply selected C1-C6 items against the live draft revision atomically."""

        if not re.fullmatch(r"[a-f0-9]{32}", attempt_id):
            raise _request_error("提案标识不正确。")
        expected_revision = payload.get("expected_revision")
        if isinstance(expected_revision, bool) or not isinstance(expected_revision, int):
            raise _request_error("expected_revision 必须是整数。")
        requested_resolutions = payload.get("resolutions")
        if not isinstance(requested_resolutions, Mapping) or not requested_resolutions:
            raise _request_error("至少需要选择一项命座处理方式。")
        if len(requested_resolutions) > 6 or any(
            target_id not in {f"C{index}" for index in range(1, 7)}
            or decision not in {"apply_ai", "keep_current", "reject"}
            for target_id, decision in requested_resolutions.items()
        ):
            raise _request_error("命座处理方式只能针对 C1–C6，并选择应用建议、保留当前内容或拒绝建议。")

        with PersistenceUnitOfWork(self.database_path) as unit:
            run = _get_generation_run(unit, run_id)
            draft_record = next(
                (
                    record for record in unit.combat_skillkit_drafts.list()
                    if record.schema_version == "combat_authoring_draft_v1"
                    and record.payload.get("run_id") == run_id
                ),
                None,
            )
            if draft_record is None:
                raise _request_error("创作草稿不存在。")
            if draft_record.revision != expected_revision:
                raise _conflict_error("创作草稿刚刚更新；已保留提案，请刷新后重新比较命座内容。")

            audits = copy.deepcopy(run.audits)
            audit = next(
                (
                    item for item in audits
                    if isinstance(item, dict) and item.get("attempt_id") == attempt_id
                ),
                None,
            )
            if (
                audit is None
                or audit.get("stage") != "authoring_numeric"
                or audit.get("proposal_scope") not in {"constellations", "all"}
                or audit.get("attempt_state") != "COMPLETED"
                or audit.get("outcome") != "SUCCEEDED"
                or audit.get("proposal_rejected") is True
                or audit.get("candidate_parent_attempt_id") is not None
                or not isinstance(audit.get("proposal_payload"), Mapping)
            ):
                raise _conflict_error("已保存的整组六命座提案不可用；草稿没有修改。")

            try:
                proposal = CombatAuthoringNumericIRV1.model_validate(audit["proposal_payload"])
            except ValidationError:
                raise _conflict_error("已保存的六命座提案格式无法安全读取；草稿没有修改。") from None
            proposal_by_id = {item.id: item for item in proposal.constellations}
            target_constellation_id = audit.get("target_constellation_id")
            proposal_scope = audit.get("proposal_scope")
            if (
                not proposal_by_id
                or (
                    target_constellation_id is None
                    and (
                        proposal_scope not in {"constellations", "all"}
                        or (
                            proposal_scope == "constellations"
                            and (
                                proposal.values
                                or proposal.rotations
                                or set(proposal_by_id) != {f"C{index}" for index in range(1, 7)}
                            )
                        )
                    )
                )
                or (
                    target_constellation_id is not None
                    and (
                        proposal_scope not in {"constellations", "all"}
                        or proposal.values
                        or proposal.rotations
                        or set(proposal_by_id) != {target_constellation_id}
                    )
                )
            ):
                raise _conflict_error("已保存提案不包含要求范围内的独立命座；草稿没有修改。")

            current_authoring = CombatAuthoringDraftV1.model_validate(draft_record.payload)
            current_snapshot = {
                "revision": draft_record.revision,
                "draft": draft_record.payload,
            }
            item_states = {
                item["id"]: item
                for item in _authoring_constellation_items(
                    audit,
                    audit["proposal_payload"],
                    audits,
                    current_snapshot,
                )
            }
            resolutions = audit.get("constellation_resolutions")
            resolutions = dict(resolutions) if isinstance(resolutions, Mapping) else {}
            numeric = current_authoring.numeric or CombatAuthoringNumericIRV1()
            current_by_id = {item.id: item for item in numeric.constellations}
            changed_items: list[tuple[str, Any, Any]] = []

            for target_id, requested_decision in requested_resolutions.items():
                prior_decision = resolutions.get(target_id)
                resolved_value = {
                    "apply_ai": "APPLIED",
                    "keep_current": "KEPT_CURRENT",
                    "reject": "REJECTED",
                }[requested_decision]
                if prior_decision in {"APPLIED", "KEPT_CURRENT", "REJECTED"}:
                    if prior_decision != resolved_value:
                        raise _conflict_error(f"{target_id} 已处理，不能用过期操作改变该项决定。")
                    continue

                item_state = item_states.get(target_id)
                if item_state is None:
                    raise _conflict_error(f"提案中没有 {target_id}；草稿没有修改。")
                if requested_decision == "reject":
                    resolutions[target_id] = "REJECTED"
                    continue
                if requested_decision == "keep_current":
                    if item_state["status"] != "CONFLICT":
                        raise _conflict_error(f"{target_id} 当前没有需要保留的冲突内容。")
                    resolutions[target_id] = "KEPT_CURRENT"
                    continue

                if item_state.get("rule_issues"):
                    raise _conflict_error(
                        f"{target_id} 不符合固定命座规则，不能应用；有效命座提案仍保留。"
                    )
                if item_state["status"] == "APPLIED":
                    resolutions[target_id] = "APPLIED"
                    continue

                previous = current_by_id.get(target_id)
                proposed = _authoring_constellation_with_fixed_structure(
                    proposal_by_id[target_id],
                    include_r=current_authoring.r_status == "DEFINED",
                )
                next_constellations = [
                    item for item in numeric.constellations if item.id != target_id
                ]
                next_constellations.append(proposed)
                numeric = numeric.model_copy(update={
                    "constellations": sorted(next_constellations, key=lambda item: int(item.id[1:])),
                })
                current_by_id[target_id] = proposed
                resolutions[target_id] = "APPLIED"
                changed_items.append((target_id, previous, proposed))

            updated_record = draft_record
            if changed_items:
                current_authoring.numeric = numeric
                previous_finalization = current_authoring.finalization
                current_authoring.finalization = CombatAuthoringFinalizationV1(
                    status="IN_PROGRESS",
                    finalized_at=previous_finalization.finalized_at,
                    finalized_revision=previous_finalization.finalized_revision,
                    source_revision=previous_finalization.source_revision,
                    design_id=previous_finalization.design_id,
                    content_version=previous_finalization.content_version,
                    content_digest=previous_finalization.content_digest,
                )
                candidate = CombatAuthoringDraftV1.model_validate(
                    current_authoring.model_dump(mode="json")
                )
                try:
                    updated_record = unit.combat_skillkit_drafts.update(
                        draft_record.draft_id,
                        draft_record.revision,
                        payload=candidate.model_dump(mode="json"),
                        source_fingerprint=draft_record.source_fingerprint,
                    )
                except PersistenceWriteConflictError:
                    raise _conflict_error("创作草稿刚刚更新；当前提案仍保留，请刷新后重新比较。") from None
                last_target, last_before, last_after = changed_items[-1]
                audit.update({
                    "last_applied_constellation_id": last_target,
                    "last_applied_before": last_before.model_dump(mode="json") if last_before else None,
                    "last_applied_after": last_after.model_dump(mode="json"),
                    "last_applied_draft_revision": updated_record.revision,
                    "last_applied_at": datetime.now(timezone.utc).isoformat(),
                })

            audit["constellation_resolutions"] = resolutions
            resolved_states = {
                item["id"]: (
                    resolutions.get(item["id"])
                    or item["status"]
                )
                for item in _authoring_constellation_items(
                    audit,
                    audit["proposal_payload"],
                    audits,
                    {"revision": updated_record.revision, "draft": updated_record.payload},
                )
            }
            proposal_resolved = proposal_scope == "constellations" and all(
                state in {"APPLIED", "KEPT_CURRENT", "REJECTED"}
                for state in resolved_states.values()
            ) and len(resolved_states) == len(proposal_by_id)
            audit["proposal_resolved"] = proposal_resolved
            audit["proposal_applied"] = proposal_resolved and all(
                state == "APPLIED" for state in resolved_states.values()
            )
            if proposal_resolved:
                audit["proposal_resolved_at"] = datetime.now(timezone.utc).isoformat()
                audit["applied_draft_revision"] = updated_record.revision

            try:
                unit.combat_skillkit_generation_runs.update(
                    run_id,
                    expected_revision=run.revision,
                    audits=audits,
                )
            except PersistenceWriteConflictError:
                raise _conflict_error("提案记录刚刚更新；草稿修改已回滚，请刷新后重试。") from None
            character_id = run.character_id

        response = self._authoring_draft_response(character_id, updated_record)
        response["constellation_resolution"] = {
            "attempt_id": attempt_id,
            "resolutions": resolutions,
            "proposal_resolved": proposal_resolved,
        }
        return response

    def update_authoring_constellation_proposal(
        self,
        run_id: str,
        attempt_id: str,
        target_id: str,
        payload: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Persist editable candidate fields in the numeric proposal audit only."""

        if not re.fullmatch(r"[a-f0-9]{32}", attempt_id):
            raise _request_error("提案标识不正确。")
        if target_id not in {f"C{index}" for index in range(1, 7)}:
            raise _request_error("命座目标必须为 C1–C6。")
        expected_revision = payload.get("expected_revision")
        if isinstance(expected_revision, bool) or not isinstance(expected_revision, int):
            raise _request_error("expected_revision 必须是整数。")
        allowed_fields = {"expected_revision", "name", "effect"}
        if set(payload) - allowed_fields or not (set(payload) & {"name", "effect"}):
            raise _request_error("候选修改只允许提交名称或效果字段。")
        if target_id == "C3" and "effect" in payload:
            raise WebApplicationError(
                "COMBAT_CONSTELLATION_C3_FIXED",
                "C3 的等级提升规则由程序固定；待审阶段只能修改名称。",
                status_code=422,
                stage="authoring_numeric",
                retryable=False,
            )
        for field, maximum in (("name", 120), ("effect", 2000)):
            if field not in payload:
                continue
            value = payload[field]
            if not isinstance(value, str) or not value.strip() or len(value) > maximum:
                raise _request_error(f"{field} 必须为 1–{maximum} 字的非空文本。")

        with PersistenceUnitOfWork(self.database_path) as unit:
            run = _get_generation_run(unit, run_id)
            draft_record = next(
                (
                    record for record in unit.combat_skillkit_drafts.list()
                    if record.schema_version == "combat_authoring_draft_v1"
                    and record.payload.get("run_id") == run_id
                ),
                None,
            )
            if draft_record is None:
                raise _request_error("创作草稿不存在。")
            if draft_record.revision != expected_revision:
                raise _conflict_error("创作草稿已变化；候选修改未保存，请刷新后重新编辑。")

            audits = copy.deepcopy(run.audits)
            candidate_record = _pending_constellation_proposal_candidate(
                audits, attempt_id, target_id
            )
            if candidate_record is None:
                raise _conflict_error("此命座提案不存在、已结束或目标已处理；草稿保持不变。")
            audit, proposal, current_item = candidate_record
            updated_item = current_item.model_copy(update={
                field: payload[field]
                for field in ("name", "effect")
                if field in payload
            })
            updated_item = _authoring_constellation_with_fixed_structure(
                updated_item,
                include_r=draft_record.payload.get("r_status") == "DEFINED",
            )
            rule_issues = _authoring_constellation_rule_issues(
                updated_item.model_dump(mode="json"),
                include_r=draft_record.payload.get("r_status") == "DEFINED",
            )
            if rule_issues:
                raise WebApplicationError(
                    "COMBAT_CONSTELLATION_PROPOSAL_RULE_INVALID",
                    "候选未通过命座固定规则；提案和原草稿均保持不变。",
                    status_code=422,
                    stage="authoring_numeric",
                    retryable=False,
                    details={"issues": rule_issues},
                )

            before = current_item.model_dump(mode="json")
            next_constellations = [
                updated_item if item.id == target_id else item
                for item in proposal.constellations
            ]
            updated_proposal = proposal.model_copy(update={"constellations": next_constellations})
            audit["proposal_payload"] = updated_proposal.model_dump(mode="json")
            edits = audit.get("constellation_edits")
            edits = list(edits) if isinstance(edits, list) else []
            edits.append({
                "target_id": target_id,
                "before": before,
                "after": updated_item.model_dump(mode="json"),
                "edited_fields": sorted(field for field in ("name", "effect") if field in payload),
                "at": datetime.now(timezone.utc).isoformat(),
            })
            audit["constellation_edits"] = edits
            try:
                unit.combat_skillkit_generation_runs.update(
                    run_id,
                    expected_revision=run.revision,
                    audits=audits,
                )
            except PersistenceWriteConflictError:
                raise _conflict_error("命座提案刚刚更新；请刷新后检查当前候选。") from None
        updated_run = self.get_ai_generation_run(run_id)
        proposal_view = updated_run.get("authoring_numeric_proposal")
        if not isinstance(proposal_view, Mapping) or proposal_view.get("attempt_id") != attempt_id:
            raise _conflict_error("候选已保存，但提案当前不可恢复；请刷新任务记录。")
        return dict(proposal_view)

    def _finish_authoring_skill_attempt(self, run_id: str, attempt_id: str, audit: Mapping[str, Any]) -> None:
        with PersistenceUnitOfWork(self.database_path) as unit:
            current = _get_generation_run(unit, run_id)
            audits = copy.deepcopy(current.audits)
            for item in audits:
                if isinstance(item, dict) and item.get("attempt_id") == attempt_id:
                    item.update(audit)
                    item["attempt_state"] = "COMPLETED"
                    break
            else:
                raise RuntimeError("local skill proposal audit reservation is missing")
            if item.get("outcome") == "SUCCEEDED":
                for previous in audits:
                    if not isinstance(previous, dict) or previous is item or previous.get("outcome") != "SUCCEEDED":
                        continue
                    same_name_target = (
                        item.get("stage") == previous.get("stage") == "authoring_name"
                        and item.get("target_type") in {"skill", "skill_group", "constellation", "constellation_group"}
                        and previous.get("target_type") == item.get("target_type")
                        and previous.get("target_id") == item.get("target_id")
                        and previous.get("source_constellation_proposal_attempt_id") == item.get("source_constellation_proposal_attempt_id")
                    )
                    same_mechanic_target = (
                        item.get("stage") == previous.get("stage") == "authoring_numeric"
                        and item.get("target_constellation_id") is not None
                        and previous.get("candidate_parent_attempt_id") == item.get("candidate_parent_attempt_id")
                        and previous.get("target_constellation_id") == item.get("target_constellation_id")
                    )
                    if same_name_target or same_mechanic_target:
                        # A failed retry never retires a reviewable proposal.
                        previous.update(proposal_superseded=True, superseded_by=attempt_id)
            if item.get("stage") == "authoring_name" and item.get("outcome") == "SUCCEEDED" and item.get("target_type") in {"skill", "skill_group"}:
                for previous in audits:
                    if (
                        not isinstance(previous, dict) or previous.get("attempt_id") == attempt_id
                        or previous.get("stage") != "authoring_name" or previous.get("outcome") != "SUCCEEDED"
                        or previous.get("proposal_applied") or previous.get("proposal_rejected") or previous.get("proposal_superseded")
                    ):
                        continue
                    if _authoring_name_review_projection(previous)[2] == "INVALIDATED":
                        # Preserve the old proposal verbatim. Only a successful
                        # replacement retires it, so failed requests lose no history.
                        previous.update(proposal_superseded=True, superseded_by=attempt_id, superseded_at=datetime.now(timezone.utc).isoformat())
            unit.combat_skillkit_generation_runs.update(run_id, expected_revision=current.revision, audits=audits)

    def get_draft(self, draft_id: str) -> dict[str, Any]:
        with PersistenceUnitOfWork(self.database_path) as unit:
            record = unit.combat_skillkit_drafts.get(draft_id)
        if record.schema_version != COMBAT_SKILLKIT_V2:
            raise WebApplicationError(
                "COMBAT_SKILLKIT_DRAFT_NOT_FOUND",
                "所选记录不是 SkillKit V2 草稿；请按创作草稿 ID 打开。",
                status_code=404,
                stage="combat_skillkit_draft",
                retryable=False,
            )
        response = _draft_payload(record)
        response["canon_publication_status"] = "NOT_PUBLISHED"
        try:
            formal = self.world.get_character(record.character_id)
        except CombatWorldError as error:
            response["canon_publication_status"] = "UNAVAILABLE"
            response["canon_publication_error"] = str(error)
        else:
            if (
                formal.kit.get("authoring_source") is not None
                and formal.kit.get("authoring_source") == record.payload.get("authoring_source")
                and mechanic_content_digest(formal.kit) == mechanic_content_digest(record.payload)
                and evaluate_combat_skillkit(_validate_kit(record.payload))["mechanism_verification"]["verified"]
            ):
                response["canon_publication_status"] = "RUNTIME_KIT_WRITTEN"
        return response

    def create_draft(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        kit = _validate_kit(payload.get("kit"))
        source_fingerprint = payload.get("source_fingerprint")
        if not isinstance(source_fingerprint, str) or not source_fingerprint:
            raise _request_error("source_fingerprint 必须是非空字符串。")
        if kit.source_fingerprint != source_fingerprint:
            raise _request_error("SkillKit 与角色来源版本不一致。")
        try:
            source = self.world.get_character(kit.character_id)
        except CombatWorldError as error:
            is_new_local_candidate = (
                kit.source_world == "new_character"
                and kit.character_id.startswith("combat_candidate_")
                and "未找到" in str(error)
            )
            if not is_new_local_candidate:
                raise _world_error(error) from error
            source = None
        if source is not None and source.source_fingerprint != source_fingerprint:
            raise _conflict_error("正式角色资料已变化，请重新载入后再保存草稿。")
        with PersistenceUnitOfWork(self.database_path) as unit:
            record = unit.combat_skillkit_drafts.create(
                kit.character_id, COMBAT_SKILLKIT_V2, source_fingerprint,
                kit.model_dump(mode="json"),
            )
        return _draft_payload(record)

    def update_draft(self, draft_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        expected_revision = payload.get("expected_revision")
        if not isinstance(expected_revision, int) or isinstance(expected_revision, bool):
            raise _request_error("expected_revision 必须是整数。")
        try:
            with PersistenceUnitOfWork(self.database_path) as unit:
                current = unit.combat_skillkit_drafts.get(draft_id)
                if current.schema_version != COMBAT_SKILLKIT_V2:
                    raise WebApplicationError(
                        "COMBAT_SKILLKIT_DRAFT_NOT_FOUND",
                        "所选记录不是 SkillKit V2 草稿。",
                        status_code=404,
                        stage="combat_skillkit_draft",
                        retryable=False,
                    )
                kit = _validate_kit(payload.get("kit"))
                if kit.character_id != current.character_id:
                    raise _request_error("保存过程中不能更换角色 ID。")
                source_fingerprint = current.source_fingerprint
                if kit.source_fingerprint != source_fingerprint:
                    raise _request_error("草稿不能自行修改其来源版本指纹。")
                record = unit.combat_skillkit_drafts.update(
                    draft_id,
                    expected_revision,
                    payload=kit.model_dump(mode="json"),
                    source_fingerprint=source_fingerprint,
                )
        except PersistenceWriteConflictError:
            raise _conflict_error("草稿已被其他编辑更新，请重新载入并检查修改差异。") from None
        return _draft_payload(record)

    def _assert_authoring_runtime_source_current(self, kit: CombatSkillKitV2) -> None:
        """Reject compiled candidates whose finalized creative source has changed."""

        source = kit.authoring_source
        if source is None:
            return
        with PersistenceUnitOfWork(self.database_path) as unit:
            try:
                record = unit.combat_skillkit_drafts.get(source.authoring_draft_id)
            except PersistenceRecordNotFoundError:
                raise _conflict_error(
                    "Runtime 候选关联的创作定稿已不存在；不能复用旧验证证据。"
                ) from None
        if record.schema_version != "combat_authoring_draft_v1":
            raise _conflict_error("Runtime 候选的来源记录类型不匹配；不能继续验证或写回。")
        try:
            draft = CombatAuthoringDraftV1.model_validate(record.payload)
        except (ValidationError, TypeError, ValueError):
            raise _conflict_error("Runtime 候选的创作来源结构无法读取；请重新完成创作定稿和编译。") from None
        source_fingerprint_matches = record.source_fingerprint == kit.source_fingerprint
        if not source_fingerprint_matches:
            # A published kit is reread with the new containing Canon fingerprint.
            # Accept that bookkeeping change only for the exact current Canon
            # design, never for a client-modified kit carrying a copied source ID.
            try:
                formal = self.world.get_character(record.character_id)
            except CombatWorldError:
                formal = None
            source_fingerprint_matches = bool(
                formal is not None
                and formal.source_fingerprint == kit.source_fingerprint
                and formal.kit.get("authoring_source") == source.model_dump(mode="json")
                and mechanic_content_digest(formal.kit) == mechanic_content_digest(kit)
            )
        if (
            draft.finalization.status != "FINALIZED"
            or draft.finalization.finalized_revision != record.revision
        ):
            raise _conflict_error(
                "创作定稿已修改或重新打开；旧 Runtime 候选及验证证据不能用于当前设计。"
            )
        try:
            current_source = _authoring_runtime_source(draft, record)
        except (ValidationError, TypeError, ValueError):
            raise _conflict_error("Runtime 候选的创作来源已失效；请重新完成创作定稿和编译。") from None
        expected_gaps = _authoring_runtime_gaps(draft)
        expected_gap_digest = _content_sha256(expected_gaps) if expected_gaps else None
        if (
            draft.finalization.content_digest != _content_sha256(_authoring_canon_snapshot(draft))
            or draft.finalization.runtime_gap_acknowledgement_digest != expected_gap_digest
            or current_source != source
            or not source_fingerprint_matches
        ):
            raise _conflict_error(
                "创作定稿已修改或 Runtime GAP 确认已失效；旧候选与验证证据不能用于当前设计。"
            )

    def evaluate(self, kit_payload: Any, *, draft_id: str | None = None, expected_revision: int | None = None) -> dict[str, Any]:
        kit = _validate_kit(kit_payload)
        self._assert_authoring_runtime_source_current(kit)
        evaluation = evaluate_combat_skillkit(kit)
        canon_findings: list[dict[str, Any]] = []
        canon_status = "NOT_RUN"
        try:
            source = self.world.get_character(kit.character_id)
        except CombatWorldError:
            source = None
        if source is not None:
            canon_status = "PASSED"
            if source.source_fingerprint != kit.source_fingerprint:
                canon_status = "FAILED"
                canon_findings.append({"code": "CANON_SOURCE_STALE", "field_path": "source_fingerprint", "blocking": True, "message": "正式角色战斗资料已在本次草稿之后更新。", "suggestion": "重新载入正式角色并将草稿修改迁移到最新版本。"})
            source_identity = source.kit["combat_identity"]
            proposal_identity = kit.combat_identity.model_dump()
            unresolved_identity_fields = [
                field
                for field in ("element", "combat_profession", "team_role")
                if source_identity.get(field) in {None, "", "unresolved"}
            ]
            conflicting_identity_fields = [
                field
                for field in ("element", "combat_profession", "team_role")
                if source_identity.get(field) not in {None, "", "unresolved"}
                and source_identity.get(field) != proposal_identity.get(field)
            ]
            if conflicting_identity_fields:
                canon_status = "FAILED"
                for field in conflicting_identity_fields:
                    canon_findings.append({"code": "CANON_IDENTITY_MISMATCH", "field_path": f"combat_identity.{field}", "blocking": True, "message": "角色的已确定战斗身份与当前设计不一致。", "suggestion": "保留 Canon 已明确的身份值；未确定字段可作为待审核设计。"})
            elif unresolved_identity_fields:
                if canon_status != "FAILED":
                    canon_status = "WARNING"
                for field in unresolved_identity_fields:
                    canon_findings.append({"code": "CANON_IDENTITY_UNRESOLVED", "field_path": f"combat_identity.{field}", "blocking": False, "message": "Canon 尚未确定此战斗身份；本次检查不能确认候选值是否为正式设定。", "suggestion": "将提案保留为待审核草稿，并在正式确认前不要写入 Canon。"})
        else:
            canon_findings.append({"code": "CANON_NOT_LINKED", "field_path": "character_id", "blocking": False, "message": "新角色草稿尚无正式 Canon 角色记录。", "suggestion": "保持为工作台草稿；正式建档需要独立人工流程。"})
        evaluation["canon"] = {"status": canon_status, "findings": canon_findings}
        evaluation["findings"].extend(canon_findings)
        if canon_status != "PASSED" or canon_findings:
            evaluation["review_state"] = "REVIEW_REQUIRED"
            if canon_status == "FAILED":
                evaluation["status"] = "REVIEW_REQUIRED"
        updated_payload = kit.model_dump(mode="json")
        updated_payload["validation_metadata"] = {
            **updated_payload.get("validation_metadata", {}),
            "review_state": evaluation["review_state"],
            "findings": evaluation["findings"],
            "structure_status": evaluation["structure_status"],
            "human_review_state": "REVIEW_REQUIRED",
            "mechanism_verification": evaluation["mechanism_verification"],
        }
        if draft_id is not None:
            if not isinstance(expected_revision, int) or isinstance(expected_revision, bool):
                raise _request_error("expected_revision 必须是整数。")
            try:
                with PersistenceUnitOfWork(self.database_path) as unit:
                    record = unit.combat_skillkit_drafts.get(draft_id)
                    if record.revision != expected_revision:
                        raise _conflict_error("草稿已被其他编辑更新，请重新载入。")
                    updated = unit.combat_skillkit_drafts.update(
                        draft_id, expected_revision, payload=updated_payload,
                        source_fingerprint=record.source_fingerprint,
                    )
                    record = unit.combat_skillkit_drafts.save_review(
                        draft_id, updated.revision, review=evaluation,
                        review_state=evaluation["review_state"],
                    )
            except PersistenceWriteConflictError:
                raise _conflict_error("草稿已被其他编辑更新，请重新载入并检查修改差异。") from None
            evaluation["draft"] = _draft_payload(record)
        evaluation["kit"] = updated_payload
        return evaluation

    def simulate(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        kits_payload = payload.get("kits")
        events = payload.get("events")
        if not isinstance(kits_payload, list) or not kits_payload or len(kits_payload) > 4:
            raise _request_error("推演队伍需要 1–4 个角色技能组。")
        if not isinstance(events, list) or len(events) > 300:
            raise _request_error("推演事件列表无效或超过 300 项。")
        kits = [_validate_kit(item) for item in kits_payload]
        return simulate_combat_skillkits(
            kits,
            events,
            team_rules=payload.get("team_rules") if isinstance(payload.get("team_rules"), dict) else {},
            initial_active_actor_id=payload.get("initial_active_actor_id"),
            initial_support_meter=payload.get("initial_support_meter", 0),
            constellations=payload.get("constellations", {}),
        )

    def preview_writeback(self, draft_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        record = self.get_draft(draft_id)
        expected_revision = payload.get("expected_revision")
        if expected_revision != record["revision"]:
            raise _conflict_error("草稿已变化，请重新载入并检查修改差异。")
        self._assert_authoring_runtime_source_current(_validate_kit(record["kit"]))
        if (record["review_state"] != "VALIDATED" or not record.get("review")
                or evaluate_combat_skillkit(_validate_kit(record["kit"]))["review_state"] != "VALIDATED"):
            raise _conflict_error("草稿尚未通过设计评估，不能预览正式写回。")
        try:
            preview = self.world.preview_writeback(
                record["character_id"], record["kit"],
                expected_fingerprint=record["source_fingerprint"],
            )
        except CombatWorldError as error:
            raise _world_error(error) from error
        return {"schema_version": "combat-skillkit-writeback-preview/2.0", **preview}

    def writeback(self, draft_id: str, payload: Mapping[str, Any]) -> dict[str, Any]:
        record = self.get_draft(draft_id)
        if payload.get("expected_revision") != record["revision"]:
            raise _conflict_error("草稿已变化，请重新载入并检查修改差异。")
        self._assert_authoring_runtime_source_current(_validate_kit(record["kit"]))
        if (record["review_state"] != "VALIDATED" or not record.get("review")
                or evaluate_combat_skillkit(_validate_kit(record["kit"]))["review_state"] != "VALIDATED"):
            raise _conflict_error("草稿尚未通过设计评估，不能写入正式世界观。")
        confirmation = payload.get("confirmation")
        try:
            character = self.world.writeback(
                record["character_id"], record["kit"],
                expected_fingerprint=record["source_fingerprint"],
                confirmation=confirmation if isinstance(confirmation, str) else "",
            )
        except CombatWorldError as error:
            raise _world_error(error) from error
        return {
            "schema_version": "combat-skillkit-writeback-result/2.0",
            "character_id": character.character_id,
            "source_status": character.source_status,
            "source_fingerprint": character.source_fingerprint,
            "kit": character.kit,
        }

    def generate_with_ai(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        scope = payload.get("scope")
        if isinstance(scope, list) and "all" in scope:
            return self._generate_full_skillkit_synchronously(payload)
        character_id = payload.get("character_id")
        brief = payload.get("brief")
        scope = payload.get("scope")
        if not isinstance(character_id, str) or not isinstance(brief, str) or not brief.strip():
            raise _request_error("AI 设计需要角色 ID 和非空需求。")
        if not isinstance(scope, list) or not scope or not all(isinstance(item, str) for item in scope):
            raise _request_error("AI 设计必须显式指定修改范围。")
        allowed_scope = {"all", "combat_identity", "resources", "states", "triggers", "timelines", "level_scaling", "constellations", "team_synergy"}
        if any(item not in allowed_scope and not (item.startswith("skills.") and item.split(".", 1)[1] in ALL_SKILL_SLOTS) for item in scope):
            raise _request_error("AI 修改范围包含不支持的字段。")
        try:
            world_character = self.world.get_character(character_id)
            current_kit = world_character.kit
            character_context = world_character.context
            source_fingerprint = world_character.source_fingerprint
            display_name = world_character.display_name
        except CombatWorldError as error:
            current_kit = payload.get("current_kit")
            if not isinstance(current_kit, Mapping):
                raise _world_error(error) from error
            parsed_kit = _validate_kit(current_kit)
            if (
                parsed_kit.character_id != character_id
                or parsed_kit.source_world != "new_character"
                or not character_id.startswith("combat_candidate_")
                or "未找到" not in str(error)
            ):
                raise _request_error("AI 设计的角色 ID 或来源不匹配。")
            source_fingerprint = parsed_kit.source_fingerprint
            display_name = parsed_kit.display_name
            character_context = payload.get("character_context", {})
            if not isinstance(character_context, Mapping):
                raise _request_error("新角色上下文必须是 JSON 对象。")
            current_kit = parsed_kit.model_dump(mode="json")
        provider = self._provider_configuration()
        model = self._build_model(provider)
        system_contract = _with_combat_generation_quality_contract((
            "你是游戏战斗技能设计助手。只输出 CombatSkillKit V2 根 JSON 对象。"
            "严格遵守给定结构与 Canon 上下文；不得新增正式世界观事实或公共反应规则。"
            "按请求范围创作；范围外数据必须保持不变。所有规则必须结构化表达；"
            "完整技能组必须为普通攻击、被动、E、Q、Support 提供名称、描述、input_type 和可执行机制，"
            "E/Q 还必须提供冷却、充能或明确资源消耗。"
            "并给出一个有效战斗属性、六职业之一、明确队伍职责、C1–C6 和普通攻击/E/Q 的 1–15 级成长曲线。"
            "完整技能组的必需技能不能标记 UNRESOLVED；不配置的 R 必须明确使用 NO_SKILL。"
            "若 Canon 战斗身份为 unresolved，应依据用户 brief 生成候选战斗身份；已确定的 Canon 身份必须保持一致。"
            "自然语言字段使用与用户 brief 相同的语言；不要使用占位名称或空白描述。"
        ))
        view = NpcCharacterView(
            character_id=character_id,
            display_name=display_name,
            occupation="combat design subject",
            surface_traits=(), values=(), knowledge_style="", speech_style="",
            communication_habits=(), default_information_behavior="", public_address=display_name,
        )
        prompt = AgentPrompt(
            system_contract=system_contract,
            character=view,
            runtime=NpcRuntimeView(
                story_id="combat_designer_v2", story_title="Combat Designer V2",
                participation_role=None, active_case_ids=(), active_incident_ids=(),
            ),
            messages=(ConversationMessage("user", "按结构化输入完成技能组设计。"),),
            available_tools=(),
            session_id=f"combat-designer-{uuid4().hex}",
            turn_number=1,
            response_format="combat_skillkit_v2",
            authoring_payload={
                "brief": brief,
                "scope": scope,
                "character_context": character_context,
                "current_skillkit": current_kit,
                "canon_source_fingerprint": source_fingerprint,
            },
        )
        try:
            with default_invocation_context(budget_seconds=90.0):
                turn = model.generate(prompt)
        except (ModelError, ModelConfigurationError) as error:
            audits = model_invocations_from_error(error)
            details = _ai_generation_failure_details(
                error,
                response_contract="combat_skillkit_v2",
                model_invocations=audits,
                provider=provider.route.provider_id,
                model=provider.route.model_id,
            )
            details.update({
                "automatic_repair_status": "NOT_ATTEMPTED",
                "automatic_repair_attempts": 0,
                "automatic_repair_reason": (
                    "REPAIR_SOURCE_UNAVAILABLE"
                    if isinstance(error, (ModelMalformedResponseError, ModelOutputTruncatedError))
                    else "PROVIDER_OR_INTERNAL_FAILURE_NOT_REPAIRABLE"
                ),
            })
            if isinstance(error, ModelMalformedResponseError):
                truncated = details["reason_code"] == "OUTPUT_TRUNCATED"
                raise WebApplicationError(
                    "COMBAT_SKILLKIT_AI_OUTPUT_TRUNCATED"
                    if truncated
                    else "COMBAT_SKILLKIT_AI_RESPONSE_INVALID",
                    "模型输出已截断，完整技能组未生成；原草稿未修改。"
                    if truncated
                    else "模型已返回内容，但响应结构无法解析；原草稿未修改。",
                    status_code=502,
                    stage="ai_response",
                    retryable=False,
                    details=details,
                    model_invocations=audits,
                ) from None
            raise WebApplicationError(
                "COMBAT_SKILLKIT_AI_FAILED",
                _model_failure_message(error),
                status_code=502,
                stage="ai_provider",
                retryable=False,
                details=details,
                model_invocations=audits,
            ) from None
        if not isinstance(turn.structured_output, Mapping):
            audits = (
                (turn.invocation,)
                if isinstance(turn.invocation, ModelInvocationAudit)
                else ()
            )
            details = _ai_generation_failure_details(
                None,
                response_contract="combat_skillkit_v2",
                model_invocations=audits,
                provider=provider.route.provider_id,
                model=provider.route.model_id,
                reason_code="STRUCTURED_OUTPUT_MISSING",
                failure_category="response_contract",
            )
            details.update({
                "automatic_repair_status": "NOT_ATTEMPTED",
                "automatic_repair_attempts": 0,
                "automatic_repair_reason": "REPAIR_SOURCE_UNAVAILABLE",
            })
            raise WebApplicationError(
                "COMBAT_SKILLKIT_AI_RESPONSE_INVALID",
                "AI 返回结果不符合 Combat SkillKit V2 结构。",
                status_code=502,
                stage="ai_response",
                retryable=False,
                details=details,
                model_invocations=audits,
            )
        try:
            generated, turn, provider_invocations, automatic_repair_status, automatic_repair_attempts = (
                self._validate_scoped_skillkit_with_auto_repair(
                    model=model,
                    prompt=prompt,
                    turn=turn,
                    provider=provider,
                )
            )
        except WebApplicationError:
            raise
        except ValidationError as error:
            audits = (
                (turn.invocation,)
                if isinstance(turn.invocation, ModelInvocationAudit)
                else ()
            )
            details = _ai_generation_failure_details(
                error,
                response_contract="combat_skillkit_v2",
                model_invocations=audits,
                provider=provider.route.provider_id,
                model=provider.route.model_id,
                reason_code="SKILLKIT_SCHEMA_VALIDATION_FAILED",
                failure_category="schema_validation",
                field_errors=_safe_validation_field_errors(error),
            )
            details.update({
                "automatic_repair_status": "NOT_ATTEMPTED",
                "automatic_repair_attempts": 0,
                "automatic_repair_reason": "VALIDATOR_ERROR_NOT_REPAIRABLE",
            })
            raise WebApplicationError(
                "COMBAT_SKILLKIT_AI_RESPONSE_INVALID",
                "AI 返回结果未通过严格结构校验。",
                status_code=502,
                stage="ai_response",
                retryable=False,
                details=details,
                model_invocations=audits,
            ) from None
        except Exception as error:
            audits = (
                (turn.invocation,)
                if isinstance(turn.invocation, ModelInvocationAudit)
                else ()
            )
            details = _ai_generation_failure_details(
                error,
                response_contract="combat_skillkit_v2",
                model_invocations=audits,
                provider=provider.route.provider_id,
                model=provider.route.model_id,
                reason_code="SKILLKIT_VALIDATION_ERROR",
                failure_category="schema_validation",
            )
            details.update({
                "automatic_repair_status": "NOT_ATTEMPTED",
                "automatic_repair_attempts": 0,
                "automatic_repair_reason": "VALIDATOR_INTERNAL_ERROR_NOT_REPAIRABLE",
            })
            raise WebApplicationError(
                "COMBAT_SKILLKIT_AI_RESPONSE_INVALID",
                "AI 返回结果未通过严格结构校验。",
                status_code=502,
                stage="ai_response",
                retryable=False,
                details=details,
                model_invocations=audits,
            ) from None
        if generated.character_id != character_id:
            raise WebApplicationError(
                "COMBAT_SKILLKIT_AI_IDENTITY_MISMATCH",
                "AI 返回了不同角色 ID，结果已拒绝。",
                status_code=502, stage="ai_response", retryable=False,
                model_invocations=(
                    provider_invocations
                ),
            )
        if generated.source_fingerprint != source_fingerprint:
            raise WebApplicationError(
                "COMBAT_SKILLKIT_AI_SOURCE_MISMATCH",
                "AI 返回的世界观来源版本不一致，结果已拒绝。",
                status_code=502, stage="ai_response", retryable=False,
                model_invocations=(
                    provider_invocations
                ),
            )
        scoped = _apply_design_scope(dict(current_kit), generated.model_dump(mode="json"), scope)
        scoped["character_id"] = character_id
        scoped["display_name"] = display_name
        scoped["source_world"] = current_kit["source_world"]
        if "all" not in scope and "combat_identity" not in scope:
            scoped["combat_identity"] = copy.deepcopy(current_kit["combat_identity"])
        scoped["source_fingerprint"] = source_fingerprint
        scoped["validation_metadata"] = {"review_state": "REVIEW_REQUIRED", "findings": []}
        result_kit = _validate_kit(scoped)
        missing_fields = _missing_ai_generation_fields(result_kit, scope)
        if missing_fields:
            missing_skills = sorted(
                {
                    path.split(".", 2)[1]
                    for path in missing_fields
                    if path.startswith("skills.")
                }
            )
            missing_labels = [
                _SKILL_SLOT_LABELS[slot]
                for slot in missing_skills
                if slot in _SKILL_SLOT_LABELS
            ]
            label_summary = "、".join(missing_labels) or "身份、成长或命座字段"
            raise WebApplicationError(
                "COMBAT_SKILLKIT_AI_RESPONSE_INCOMPLETE",
                f"AI 提案缺少完整设计内容（{label_summary}），未应用到当前草稿。",
                status_code=502,
                stage="ai_response_validation",
                retryable=False,
                details={
                    "response_contract": "combat_skillkit_v2",
                    "failure_stage": "ai_response_validation",
                    "missing_skills": missing_skills,
                    "missing_fields": missing_fields,
                },
                model_invocations=(
                    provider_invocations
                ),
            )
        invocation = turn.invocation
        return {
            "schema_version": "combat-skillkit-ai-result/2.0",
            "kit": result_kit.model_dump(mode="json"),
            "review_state": "REVIEW_REQUIRED",
            "provider_audit": {
                "provider": invocation.provider if invocation else provider.route.provider_id,
                "model": invocation.model if invocation else provider.route.model_id,
                "invocation_id": (
                    f"{invocation.session_id}:{invocation.turn_number}"
                    if invocation
                    else None
                ),
                "response_contract": invocation.response_contract if invocation else "combat_skillkit_v2",
                "usage": _aggregate_usage_summary(provider_invocations),
                "automatic_repair_status": automatic_repair_status,
                "automatic_repair_attempts": automatic_repair_attempts,
                "model_invocation_count": 1 + automatic_repair_attempts,
                "provider_attempt_count": _provider_invocation_attempt_count(provider_invocations),
            },
        }

    def _validate_scoped_skillkit_with_auto_repair(
        self,
        *,
        model: Any,
        prompt: AgentPrompt,
        turn: Any,
        provider: Any,
    ) -> tuple[CombatSkillKitV2, Any, tuple[ModelInvocationAudit, ...], str, int]:
        """Validate a scoped proposal and allow one audited contract repair."""

        initial_audits = (
            (turn.invocation,)
            if isinstance(turn.invocation, ModelInvocationAudit)
            else ()
        )
        try:
            return (
                _validate_ai_skillkit_response(turn.structured_output),
                turn,
                initial_audits,
                "NOT_NEEDED",
                0,
            )
        except ValidationError as initial_error:
            initial_field_errors = _safe_validation_field_errors(
                initial_error,
                turn.structured_output,
            )
            details = _ai_generation_failure_details(
                initial_error,
                response_contract=prompt.response_format,
                model_invocations=initial_audits,
                provider=provider.route.provider_id,
                model=provider.route.model_id,
                reason_code="SKILLKIT_SCHEMA_VALIDATION_FAILED",
                failure_category="schema_validation",
                field_errors=initial_field_errors,
            )
            if not initial_audits:
                details.update({
                    "automatic_repair_status": "NOT_ATTEMPTED",
                    "automatic_repair_attempts": 0,
                    "automatic_repair_reason": "INITIAL_ATTEMPT_AUDIT_UNAVAILABLE",
                })
                raise WebApplicationError(
                    "COMBAT_SKILLKIT_AI_RESPONSE_INVALID",
                    "AI 返回结果未通过严格结构校验；缺少首轮调用审计，没有重试。",
                    status_code=502,
                    stage="ai_response",
                    retryable=False,
                    details=details,
                    model_invocations=initial_audits,
                ) from None
            repair_prompt, repair_unavailable_reason = _build_scoped_skillkit_repair_prompt(
                prompt,
                turn.structured_output,
                initial_field_errors,
            )
            if repair_prompt is None:
                details.update({
                    "automatic_repair_status": "NOT_ATTEMPTED",
                    "automatic_repair_attempts": 0,
                    "automatic_repair_reason": repair_unavailable_reason,
                })
                raise WebApplicationError(
                    "COMBAT_SKILLKIT_AI_RESPONSE_INVALID",
                    "AI 返回结果未通过严格结构校验；没有消耗额外纠错调用。",
                    status_code=502,
                    stage="ai_response",
                    retryable=False,
                    details=details,
                    model_invocations=initial_audits,
                ) from None

            repair_audits: tuple[ModelInvocationAudit, ...] = ()
            try:
                with default_invocation_context(budget_seconds=90.0):
                    repair_turn = model.generate(repair_prompt)
            except (ModelError, ModelConfigurationError) as repair_error:
                repair_audits = model_invocations_from_error(repair_error)
                details.update({
                    "automatic_repair_status": "FAILED",
                    "automatic_repair_attempts": 1,
                    "automatic_repair_reason": "REPAIR_PROVIDER_OR_RESPONSE_FAILURE",
                    "repair_failure": _safe_repair_failure_summary(
                        repair_error,
                        response_contract=prompt.response_format,
                        model_invocations=repair_audits,
                        provider=provider.route.provider_id,
                        model=provider.route.model_id,
                    ),
                })
                for field_error in details.get("field_errors", []):
                    if isinstance(field_error, dict):
                        field_error["automatic_repair"] = "ATTEMPTED_FAILED"
                raise WebApplicationError(
                    "COMBAT_SKILLKIT_AI_RESPONSE_INVALID",
                    "AI 提案未通过严格结构校验；一次有界自动纠错未成功，原草稿保持不变。",
                    status_code=502,
                    stage="ai_response",
                    retryable=False,
                    details=details,
                    model_invocations=(*initial_audits, *repair_audits),
                ) from None
            except Exception as repair_error:
                details.update({
                    "automatic_repair_status": "FAILED",
                    "automatic_repair_attempts": 1,
                    "automatic_repair_reason": "REPAIR_INTERNAL_ERROR",
                    "repair_failure": {
                        "reason_code": "REPAIR_INTERNAL_ERROR",
                        "exception_type": type(repair_error).__name__,
                    },
                })
                for field_error in details.get("field_errors", []):
                    if isinstance(field_error, dict):
                        field_error["automatic_repair"] = "ATTEMPTED_FAILED"
                raise WebApplicationError(
                    "COMBAT_SKILLKIT_AI_RESPONSE_INVALID",
                    "AI 提案未通过严格结构校验；自动纠错内部失败，原草稿保持不变。",
                    status_code=502,
                    stage="ai_response",
                    retryable=False,
                    details=details,
                    model_invocations=initial_audits,
                ) from None

            if not isinstance(repair_turn.structured_output, Mapping):
                details.update({
                    "automatic_repair_status": "FAILED",
                    "automatic_repair_attempts": 1,
                    "automatic_repair_reason": "REPAIR_STRUCTURED_OUTPUT_MISSING",
                    "repair_failure": {"reason_code": "STRUCTURED_OUTPUT_MISSING"},
                })
                for field_error in details.get("field_errors", []):
                    if isinstance(field_error, dict):
                        field_error["automatic_repair"] = "ATTEMPTED_FAILED"
                repair_audits = (
                    (repair_turn.invocation,)
                    if isinstance(repair_turn.invocation, ModelInvocationAudit)
                    else ()
                )
                raise WebApplicationError(
                    "COMBAT_SKILLKIT_AI_RESPONSE_INVALID",
                    "AI 提案未通过严格结构校验；纠错响应未包含结构化对象，原草稿保持不变。",
                    status_code=502,
                    stage="ai_response",
                    retryable=False,
                    details=details,
                    model_invocations=(*initial_audits, *repair_audits),
                )

            repair_audits = (
                (repair_turn.invocation,)
                if isinstance(repair_turn.invocation, ModelInvocationAudit)
                else ()
            )
            try:
                repaired = _validate_ai_skillkit_response(repair_turn.structured_output)
            except ValidationError as repair_error:
                repair_field_errors = _safe_validation_field_errors(
                    repair_error,
                    repair_turn.structured_output,
                )
                details.update({
                    "automatic_repair_status": "FAILED",
                    "automatic_repair_attempts": 1,
                    "automatic_repair_reason": "RESPONSE_STILL_INVALID",
                    "repair_failure": {
                        "reason_code": "SKILLKIT_SCHEMA_VALIDATION_FAILED",
                        "field_errors": repair_field_errors,
                    },
                })
                for field_error in details.get("field_errors", []):
                    if isinstance(field_error, dict):
                        field_error["automatic_repair"] = "ATTEMPTED_FAILED"
                raise WebApplicationError(
                    "COMBAT_SKILLKIT_AI_RESPONSE_INVALID",
                    "AI 提案未通过严格结构校验；一次有界自动纠错仍未通过校验，原草稿保持不变。",
                    status_code=502,
                    stage="ai_response",
                    retryable=False,
                    details=details,
                    model_invocations=(*initial_audits, *repair_audits),
                ) from None
            except Exception as repair_error:
                details.update({
                    "automatic_repair_status": "FAILED",
                    "automatic_repair_attempts": 1,
                    "automatic_repair_reason": "REPAIR_VALIDATOR_INTERNAL_ERROR",
                    "repair_failure": {
                        "reason_code": "REPAIR_VALIDATOR_INTERNAL_ERROR",
                        "exception_type": type(repair_error).__name__,
                    },
                })
                raise WebApplicationError(
                    "COMBAT_SKILLKIT_AI_RESPONSE_INVALID",
                    "AI 提案未通过严格结构校验；纠错结果校验器内部失败，原草稿保持不变。",
                    status_code=502,
                    stage="ai_response",
                    retryable=False,
                    details=details,
                    model_invocations=(*initial_audits, *repair_audits),
                ) from None
            return repaired, repair_turn, (*initial_audits, *repair_audits), "SUCCEEDED", 1

    def _generate_full_skillkit_synchronously(
        self, payload: Mapping[str, Any]
    ) -> dict[str, Any]:
        """Keep the legacy route compatible while using the same staged workflow."""

        prepared = self._prepare_staged_generation(payload)
        provider = self._provider_configuration()
        if not self._generation_capacity.acquire(blocking=False):
            raise WebApplicationError(
                "COMBAT_SKILLKIT_GENERATION_CAPACITY_REACHED",
                "当前已有两项技能组生成任务正在执行；请稍候再提交。",
                status_code=429,
                stage="generation_queue",
                retryable=False,
            )
        run_id = uuid4().hex
        try:
            try:
                with PersistenceUnitOfWork(self.database_path) as unit:
                    unit.combat_skillkit_generation_runs.create(
                        run_id,
                        character_id=prepared["character_id"],
                        source_fingerprint=prepared["source_fingerprint"],
                        brief=prepared["brief"],
                        character_context=prepared["character_context"],
                        provider=provider.route.provider_id,
                        model=provider.route.model_id,
                        scope=["all"],
                        base_kit=prepared["current_kit"],
                        pipeline_version=_STAGED_PIPELINE_VERSION,
                    )
            except sqlite3.IntegrityError:
                raise _conflict_error("该角色已有一项生成任务正在执行，请先等待或取消现有任务。") from None
            self._run_staged_generation(run_id, provider, start_stage="core_concept")
            record = self._load_generation_run(run_id)
            if record.status == "SUCCEEDED" and record.final_kit is not None:
                return _staged_ai_result(record)
            error = record.error or {}
            raise WebApplicationError(
                str(error.get("code", "COMBAT_SKILLKIT_GENERATION_FAILED")),
                str(error.get("message", "技能组生成失败；原草稿保持不变。")),
                status_code=502,
                stage=str(error.get("stage", record.current_stage)),
                retryable=False,
                details={
                    **(error.get("details", {}) if isinstance(error.get("details"), Mapping) else {}),
                    "run_id": run_id,
                    "reason_code": error.get("reason_code"),
                },
            )
        finally:
            self._generation_capacity.release()

    def _provider_configuration(self):
        # INVARIANT: 显式声明的 offline 模式必须在解析任何外部 Provider 之前
        # 就拒绝。WHY: live_provider_resolver 由 Web 装配层无条件注入，永不为
        # None，因此「resolver 非空」不能作为 offline 的放行条件。此处是第一道
        # 防线，独立于装配层是否正确传递了模式。
        # COMPAT: generation_mode 为 None 表示调用方未声明模式（既有测试与直接
        # 构造路径），维持改造前行为；Web 装配层始终显式传入模式。
        if self.generation_mode is not None and self.generation_mode != "live":
            raise WebApplicationError(
                "LLM_PROVIDER_UNCONFIGURED",
                "离线模式不提供 Live Provider 配置。",
                status_code=503, stage="ai_configuration", retryable=False,
            )
        if self.live_provider_resolver is None:
            raise WebApplicationError(
                "LLM_PROVIDER_UNCONFIGURED", "当前 Web 未提供可用的 Live Provider 配置。",
                status_code=503, stage="ai_configuration", retryable=False,
            )
        try:
            return self.live_provider_resolver()
        except LLMProviderSettingsError as error:
            raise WebApplicationError(
                error.code, error.message, status_code=error.status_code,
                stage="ai_configuration", retryable=False,
            ) from None

    def _build_model(self, provider_configuration):
        if self.model_factory is not None:
            return self.model_factory(provider_configuration)
        environment = dict(os.environ)
        environment["NPC_AGENT_MODEL"] = "live"
        environment["NPC_LLM_PROVIDER"] = provider_configuration.route.provider_id
        environment["NPC_LLM_MODEL"] = provider_configuration.route.model_id
        # WHY: A four-phase run has only three provider-call phases. The
        # shared factory may inherit NPC retry defaults, so this operation fixes
        # transport retries at zero without changing other Web consumers.
        environment["NPC_LLM_MAX_RETRIES"] = "0"
        if provider_configuration.route.base_url:
            environment["NPC_LLM_BASE_URL"] = provider_configuration.route.base_url
        try:
            return character_model_from_environment(
                environment,
                mode_override="live",
                operation="character_generation",
                runtime_route=provider_configuration.route,
                api_key_override=provider_configuration.api_key,
            )
        except ModelConfigurationError as error:
            raise WebApplicationError(
                "LLM_PROVIDER_CONFIGURATION_INVALID",
                "当前 Live Provider 配置不能用于战斗技能设计。",
                status_code=503, stage="ai_configuration", retryable=False,
            ) from error


def _combat_designer_character_view(character_id: str, display_name: str) -> NpcCharacterView:
    return NpcCharacterView(
        character_id=character_id,
        display_name=display_name,
        occupation="combat design subject",
        surface_traits=(),
        values=(),
        knowledge_style="",
        speech_style="",
        communication_habits=(),
        default_information_behavior="",
        public_address=display_name,
    )


def _combat_designer_runtime_view() -> NpcRuntimeView:
    return NpcRuntimeView(
        story_id="combat_designer_v2",
        story_title="Combat Designer V2",
        participation_role=None,
        active_case_ids=(),
        active_incident_ids=(),
    )


_CONTEXT_VALUE_OMITTED = object()


def _context_json_size(value: Any) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _fit_character_context_value(value: Any, byte_budget: int) -> tuple[Any, bool]:
    """Keep complete facts where possible and mark bounded excerpts for long text."""

    if byte_budget <= 0:
        return _CONTEXT_VALUE_OMITTED, True
    try:
        if _context_json_size(value) <= byte_budget:
            return copy.deepcopy(value), False
    except (TypeError, ValueError) as error:
        raise _request_error("角色 Canon 摘要不是可安全传递的 JSON 数据。") from error

    if isinstance(value, str):
        relevant_excerpt = _select_relevant_profile_text(value, byte_budget)
        if relevant_excerpt is not None:
            return relevant_excerpt, True

        marker = "…[中间内容因上下文预算省略；完整原文仍保留于 Canon]…"
        low = 0
        high = len(value)
        best: str | None = None
        while low <= high:
            kept_characters = (low + high) // 2
            prefix_length = (kept_characters + 1) // 2
            suffix_length = kept_characters // 2
            candidate = value[:prefix_length] + marker
            if suffix_length:
                candidate += value[-suffix_length:]
            try:
                fits = _context_json_size(candidate) <= byte_budget
            except (TypeError, ValueError) as error:
                raise _request_error("角色 Canon 摘要不是可安全传递的 JSON 数据。") from error
            if fits:
                best = candidate
                low = kept_characters + 1
            else:
                high = kept_characters - 1
        return (best if best is not None else _CONTEXT_VALUE_OMITTED), True

    if isinstance(value, Mapping):
        compact: dict[Any, Any] = {}
        truncated = False
        for key, item in value.items():
            try:
                key_size = _context_json_size(key)
                current_size = _context_json_size(compact)
            except (TypeError, ValueError) as error:
                raise _request_error("角色 Canon 摘要不是可安全传递的 JSON 数据。") from error
            comma_size = 1 if compact else 0
            child_budget = byte_budget - current_size - comma_size - key_size - 1
            fitted, child_truncated = _fit_character_context_value(item, child_budget)
            if fitted is _CONTEXT_VALUE_OMITTED:
                truncated = True
                continue
            compact[key] = fitted
            truncated = truncated or child_truncated
        if compact:
            return compact, truncated
        return _CONTEXT_VALUE_OMITTED, True

    if isinstance(value, (list, tuple)):
        compact_items: list[Any] = []
        truncated = False
        for item in value:
            try:
                current_size = _context_json_size(compact_items)
            except (TypeError, ValueError) as error:
                raise _request_error("角色 Canon 摘要不是可安全传递的 JSON 数据。") from error
            comma_size = 1 if compact_items else 0
            fitted, child_truncated = _fit_character_context_value(
                item,
                byte_budget - current_size - comma_size,
            )
            if fitted is _CONTEXT_VALUE_OMITTED:
                truncated = True
                continue
            compact_items.append(fitted)
            truncated = truncated or child_truncated
        if compact_items:
            return compact_items, truncated
        return _CONTEXT_VALUE_OMITTED, True

    return _CONTEXT_VALUE_OMITTED, True


def _select_relevant_profile_text(value: str, byte_budget: int) -> str | None:
    """Keep personality-bearing middle passages before generic long history text."""

    paragraphs = [
        paragraph.strip()
        for paragraph in re.split(r"\n\s*\n", value)
        if paragraph.strip()
    ]
    units: list[str] = []
    for paragraph in paragraphs:
        sentences = [
            sentence.strip()
            for sentence in re.split(r"(?<=[。！？!?；;])\s*", paragraph)
            if sentence.strip()
        ]
        units.extend(sentences or [paragraph])

    # This path is only for long text with recognizable person-level signals.
    # Generic text keeps the existing head/tail policy and remains traceable.
    marker = "…[按人物相关性选段；部分长文因上下文预算省略，完整原文仍保留于 Canon]…"
    selected: list[str] = []
    for unit in units:
        if profile_text_relevance(unit) < 3:
            continue
        candidate = "\n".join((marker, *selected, unit, marker))
        if _context_json_size(candidate) <= byte_budget:
            selected.append(unit)
        if len(selected) >= 1_000:
            break

    if not selected:
        return None
    candidate = "\n".join((marker, *selected, marker))
    return candidate if _context_json_size(candidate) <= byte_budget else None


def _compact_character_context_with_diagnostics(
    context: Mapping[str, Any],
) -> tuple[dict[str, Any], list[str], list[str]]:
    """Project allowed Canon sections within a budget and report any omissions."""

    compact: dict[str, Any] = {}
    omitted_sections: list[str] = []
    truncated_sections: list[str] = []
    try:
        for key in _CANON_CONTEXT_KEYS:
            if key not in context:
                continue
            current_size = _context_json_size(compact)
            comma_size = 1 if compact else 0
            key_size = _context_json_size(key)
            available = min(
                _MAX_COMPACT_CONTEXT_SECTION_BYTES,
                _MAX_COMPACT_CONTEXT_BYTES - current_size - comma_size - key_size - 1,
            )
            fitted, truncated = _fit_character_context_value(context[key], available)
            if fitted is _CONTEXT_VALUE_OMITTED:
                omitted_sections.append(key)
                continue
            compact[key] = fitted
            if truncated:
                truncated_sections.append(key)
        if _context_json_size(compact) > _MAX_COMPACT_CONTEXT_BYTES:
            raise _request_error("角色 Canon 摘要超过安全上下文预算。")
    except (TypeError, ValueError) as error:
        raise _request_error("角色 Canon 摘要不是可安全传递的 JSON 数据。") from error
    return compact, omitted_sections, truncated_sections


def _compact_character_context(context: Mapping[str, Any]) -> dict[str, Any]:
    """Preserve the run-snapshot dictionary contract with bounded profile fields."""

    compact, omitted_sections, truncated_sections = _compact_character_context_with_diagnostics(context)
    compact[_CONTEXT_BUDGET_METADATA_KEY] = {
        "omitted_sections": omitted_sections,
        "truncated_sections": truncated_sections,
    }
    profile_version = context.get(_PROFILE_CONTEXT_METADATA_KEY)
    if isinstance(profile_version, str):
        compact[_PROFILE_CONTEXT_METADATA_KEY] = profile_version
    private_profile_metadata = context.get(_PRIVATE_PROFILE_DOCUMENT_KEY)
    if isinstance(private_profile_metadata, Mapping):
        compact[_PRIVATE_PROFILE_DOCUMENT_KEY] = LocalCharacterProfileGuide.metadata_only(
            dict(private_profile_metadata)
        )
    return compact


def _has_context_value(value: Any) -> bool:
    """Treat nested empty structures as missing instead of claiming coverage."""

    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, Mapping):
        return any(_has_context_value(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        return any(_has_context_value(item) for item in value)
    return value is not None


def _character_profile_version(character_id: str, context: Mapping[str, Any]) -> str:
    """Version the selected role's allowlisted facts independently of the roster file."""

    facts, omitted_sections, truncated_sections = _compact_character_context_with_diagnostics(
        context
    )
    payload = {
        "character_id": character_id,
        "facts": facts,
        "omitted_sections": omitted_sections,
        "truncated_sections": truncated_sections,
    }
    serialized = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _source_context_changes(
    previous: Any,
    current: Any,
    prefix: str = "",
) -> list[dict[str, str]]:
    """List changed allowlisted profile paths without exposing unrelated Canon data."""

    if isinstance(previous, Mapping) and isinstance(current, Mapping):
        changes: list[dict[str, str]] = []
        for key in sorted(set(previous) | set(current)):
            path = f"{prefix}.{key}" if prefix else str(key)
            if key not in previous:
                changes.append({"field_path": path, "change_kind": "ADDED"})
            elif key not in current:
                changes.append({"field_path": path, "change_kind": "REMOVED"})
            else:
                changes.extend(_source_context_changes(previous[key], current[key], path))
        return changes
    if previous != current:
        return [{"field_path": prefix, "change_kind": "CHANGED"}]
    return []


def _authoring_skill_field_errors(error: Exception, slot: str) -> list[dict[str, Any]]:
    """Expose field/rule diagnostics without copying private skill text or inputs."""
    if isinstance(error, CreativeIRValidationError):
        if "field_errors" in error.details:
            return error.details["field_errors"]
        return _safe_creative_ir_field_errors(error, None)
    if isinstance(error, ValidationError):
        errors = []
        for issue in error.errors(include_input=False)[:16]:
            path = ""
            for part in issue["loc"]:
                path += f"[{part}]" if isinstance(part, int) else ("." if path else "") + str(part)
            path = path or "skill"
            if path == "skill" or path.startswith("skill."):
                path = f"skills.{slot}" + path[len("skill"):]
            path = re.sub(
                r"(state_definitions\[\d+\])\.(?:persistent|timed|event_bound)(?=\.)",
                r"\1",
                path,
            )
            # Only numeric schema limits are copied; never input or custom error
            # objects that might carry private user text.
            limit = issue.get("ctx", {}).get("max_length")
            message = f"字段超过 Schema 上限（最多 {limit} 字/项）。" if isinstance(limit, int) else "字段类型或结构不符合技能 Schema；必须返回完整 DEFINED 技能。"
            rule_code = issue["type"]
            if path.startswith("state_definitions[") and path.endswith(".expires_on_intent"):
                if issue["type"] == "none_required":
                    rule_code = "STATE_LIFECYCLE_EXPIRY_CONFLICT"
                    message = "timed 状态由数值阶段提供持续时间；不得同时填写事件失效条件。"
                elif issue["type"] == "missing":
                    rule_code = "STATE_LIFECYCLE_EXPIRY_REQUIRED"
                    message = "event_bound 状态必须选择一个语义失效事件。"
            errors.append({"field_path": path, "rule_code": rule_code, "message": message})
        return errors
    return [{"field_path": "slot", "rule_code": "TARGET_SLOT_MISMATCH",
             "message": f"只能返回请求的 {slot} 技能，不得替换其他槽位。"}]


def _authoring_skill_intent_repair_feedback(
    source_intent: Mapping[str, Any],
    errors: list[Any],
    local_contract: Mapping[str, Any],
    available_state_paths: list[Mapping[str, Any]],
    blocked_state_paths: list[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Give bounded correction choices using semantic fields, never runtime IDs."""

    feedback: list[dict[str, Any]] = []
    for error in errors[:16]:
        if not isinstance(error, Mapping):
            continue
        path = error.get("field_path")
        if not isinstance(path, str):
            continue
        action = _intent_action_for_legacy_path(source_intent, path)
        kind = action.get("kind") if isinstance(action, Mapping) else None
        mode = "modes" in path
        timing_options = [
            item for item in local_contract.get("intent_combinations", [])
            if isinstance(item, Mapping)
            and kind in item.get("kind", [])
            and (item.get("mode") != "main" or not mode)
            and (item.get("mode") != "required" or mode)
        ]
        code = error.get("rule_code")
        item: dict[str, Any] = {
            "field_path": path,
            "actual_value": _bounded_diff_value(_safe_value_at_path(source_intent, _parse_safe_field_path(path))),
            "rule_code": code,
            "action_kind": kind,
            "allowed_timing_intents": [row.get("timing_intent") for row in timing_options],
            "fixed_resource_bindings": local_contract.get("resource_permissions", []) if kind in {"resource_gain", "resource_spend"} else [],
        }
        state_definition_match = re.fullmatch(
            r"state_definitions\[(\d+)\](?:\.(.*))?", path
        )
        if code in {
            "STATE_LIFECYCLE_EXPIRY_CONFLICT",
            "STATE_LIFECYCLE_EXPIRY_REQUIRED",
            "R_STATE_EXPIRY_NOT_REPRESENTABLE",
        }:
            allowed_state_expiries = sorted(
                local_contract.get("supported_state_expiry_intents", [])
            )
            item["allowed_state_expiry_intents"] = allowed_state_expiries
            if state_definition_match is not None:
                state_index = int(state_definition_match.group(1))
                definitions = source_intent.get("state_definitions", [])
                if isinstance(definitions, list) and state_index < len(definitions):
                    definition = definitions[state_index]
                    if isinstance(definition, Mapping):
                        item["actual_state_definition"] = {
                            key: definition.get(key)
                            for key in (
                                "state", "name", "purpose", "lifecycle",
                                "expires_on_intent",
                            )
                            if key in definition
                        }
            item["lifecycle_choices"] = {
                "timed": {
                    "expires_on_intent": None,
                    "duration_source": "Stage C target state_<state_id>_duration_seconds",
                },
                "event_bound": {
                    "expires_on_intent": allowed_state_expiries,
                },
            }
            item["scope_preserving_repair"] = (
                "保留实际效果与触发范围。timed 状态必须使用空 expires_on_intent，持续时间由 Stage C 数值目标提供；"
                "event_bound 只能选择 supported_state_expiry_intents 中与设计语义相符的值。若无保真实现，保留错误并报告 Runtime 冲突，不能虚构时限或事件。"
            )
        if code in {"STATE_CONSUMPTION_PRECONDITION_REQUIRED", "STATE_CREATION_PATH_REQUIRED", "STATE_CREATION_ORDER_INVALID", "STATE_CONSUMPTION_PATH_REQUIRED", "RESOURCE_ID_USED_AS_STATE", "MECHANIC_ID_NAMESPACE_COLLISION"}:
            item["available_state_creation_paths"] = available_state_paths
            item["blocked_state_creation_paths"] = blocked_state_paths
            item["scope_preserving_repair"] = "保留有效效果；只能引用带 state namespace 的实际状态。没有合法创建来源时，重设计受影响效果，不能造一个 Resource/State ID 或空引用。"
        action_needs_event_binding = (
            isinstance(action, Mapping)
            and action.get("kind") == "damage"
            and (
                isinstance(action.get("condition_state"), Mapping)
                or action.get("timing_intent") == "state_consumed"
            )
        )
        if "modes[" in path and action_needs_event_binding and code in {
            "ACTION_EVENT_UNSUPPORTED",
            "STATE_CONSUMPTION_PRECONDITION_REQUIRED",
            "DAMAGE_STATE_CONDITION_EVENT_INVALID",
        }:
            state_ref = action.get("condition_state")
            if not isinstance(state_ref, Mapping):
                for definition in source_intent.get("state_definitions", []):
                    if isinstance(definition, Mapping) and isinstance(definition.get("state"), Mapping):
                        state_ref = definition["state"]
                        break
            item["mode_semantics"] = "Mode 只选择当前技能事件，不能订阅之后由普攻、E 或其他技能产生的命中事件。"
            item["required_reexpression_field"] = "skill.reactive_damage"
            item["required_state_reference"] = _bounded_diff_value(state_ref)
            item["conditioned_damage_runtime_contract"] = conditioned_damage_runtime_contract()
            item["available_state_creation_paths"] = available_state_paths
            item["blocked_state_creation_paths"] = blocked_state_paths
            item["scope_preserving_repair"] = (
                "将原伤害语义完整移到 skill.reactive_damage，填写实际 State 和真正触发它的 source_skill_slots；"
                "只有 source_skill_slots 内的 direct_hit 才能触发。若无法映射，返回 RUNTIME_GAP，不得把伤害改成无条件或删除。"
            )
        if code == "RESOURCE_DIRECTION_CONFLICT":
            item["scope_preserving_repair"] = "Stage A 资源方向固定；优先改为不依赖该资源的完整效果，不能改动 Stage A。"
        feedback.append(item)
    return feedback


def _saved_authoring_mechanic_context(
    run: Any,
    draft: Mapping[str, Any],
    *,
    source_payload: Mapping[str, Any] | None = None,
    replacing_skill_slot: str | None = None,
) -> SimpleNamespace:
    """Recover only typed dependencies that still match the saved authoring text.

    Authoring text is a lossy projection, so never guess executable state sources
    from prose. Reuse typed actions only while their saved trigger/action projection
    still matches; later manual changes cannot silently inherit stale IR evidence.
    """
    saved = draft["draft"]
    source = source_payload
    if source is None:
        source = run.skill_proposal if isinstance(run.skill_proposal, Mapping) else {}
    source_validation_error = None
    if source.get("schema_version") == COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1:
        try:
            concept = concept_ir_from_payload(saved["core_concept"])
            source = compile_skillkit_mechanic_intent(
                CombatSkillKitMechanicIntentIRV1.model_validate(source), concept
            ).model_dump(mode="json")
        except (ValidationError, CreativeIRValidationError) as error:
            source_validation_error = getattr(error, "reason_code", type(error).__name__)
            source = {}
    raw_skills = dict(source.get("skills", {}))
    applied_skill_intents: dict[str, Mapping[str, Any]] = {}
    if replacing_skill_slot is not None:
        raw_skills.pop(replacing_skill_slot, None)
    applied_state_definitions: list[Mapping[str, Any]] = []
    applied_mechanic_program = None
    for audit in run.audits:
        if not isinstance(audit, Mapping) or not audit.get("proposal_applied"):
            continue
        typed = audit.get("proposal_ir")
        if isinstance(typed, Mapping) and typed.get("slot") in ALL_SKILL_SLOTS:
            if typed.get("slot") == replacing_skill_slot:
                continue
            raw_skills[typed["slot"]] = typed.get("skill")
            source_intent = typed.get("source_intent_ir")
            if isinstance(source_intent, Mapping):
                applied_skill_intents[typed["slot"]] = source_intent
            state_definitions = audit.get("proposal_state_definitions", [])
            if isinstance(state_definitions, list):
                applied_state_definitions.extend(item for item in state_definitions if isinstance(item, Mapping))
            if isinstance(audit.get("proposal_mechanic_program"), Mapping):
                # Each accepted local proposal stores the cumulative validated
                # Generic Program that was in scope when it was generated.
                applied_mechanic_program = audit["proposal_mechanic_program"]
    verified_skills = {}
    for other_slot, raw in raw_skills.items():
        if not isinstance(raw, Mapping):
            continue
        projected = extract_authoring_draft({"skills": {other_slot: raw}}, run.run_id).skills.get(other_slot)
        current = saved["skills"].get(other_slot)
        if projected is None or not isinstance(current, Mapping):
            continue
        projected_payload = _append_reactive_damage_review_text(
            projected.model_dump(mode="json"), applied_skill_intents.get(other_slot)
        )
        matches_current_text = (
            projected_payload.get("actions") == current.get("actions")
            and projected.trigger == current.get("trigger")
        )
        if not matches_current_text:
            # Older Authoring Draft rows stored readable actions without the
            # machine event/timing token. Accept that exact legacy projection;
            # all persisted action prose and references must still match.
            legacy_projection_source = copy.deepcopy(dict(raw))
            action_groups = [legacy_projection_source.get("actions", [])]
            modes = legacy_projection_source.get("modes")
            if isinstance(modes, list):
                action_groups.extend(
                    mode.get("actions", [])
                    for mode in modes
                    if isinstance(mode, Mapping)
                )
            for actions in action_groups:
                if not isinstance(actions, list):
                    continue
                for action in actions:
                    if isinstance(action, dict):
                        action.pop("machine_event", None)
                        action.pop("timing_intent", None)
            legacy_projection = extract_authoring_draft(
                {"skills": {other_slot: legacy_projection_source}}, run.run_id
            ).skills.get(other_slot)
            matches_current_text = (
                legacy_projection is not None
                and _append_reactive_damage_review_text(
                    legacy_projection.model_dump(mode="json"), applied_skill_intents.get(other_slot)
                ).get("actions") == current.get("actions")
                and legacy_projection.trigger == current.get("trigger")
            )
        if not matches_current_text:
            continue
        try:
            verified_skills[other_slot] = SkillMechanicIRV2.model_validate(raw)
        except ValidationError:
            # An invalid historical skill is not evidence of an executable source.
            continue
    source_states = source.get("states", [])
    projected_states = extract_authoring_draft({"states": source_states}, run.run_id).states
    states_match_current_text = projected_states == saved.get("states", [])
    if not states_match_current_text and isinstance(source_states, list):
        # Earlier drafts displayed state name and lifecycle but omitted its ID.
        # Accept that exact projection only; source skill actions still have to
        # match their saved text before they can prove a creation path.
        legacy_state_source = copy.deepcopy(source_states)
        for state in legacy_state_source:
            if not isinstance(state, dict):
                continue
            state.pop("state_id", None)
            state.pop("state", None)
        legacy_state_projection = extract_authoring_draft(
            {"states": legacy_state_source}, run.run_id
        ).states
        states_match_current_text = legacy_state_projection == saved.get("states", [])
    states = (
        TypeAdapter(list[StateMechanicIRV2]).validate_python(source_states)
        if states_match_current_text
        else []
    )
    if applied_state_definitions:
        applied_states = TypeAdapter(list[StateMechanicIRV2]).validate_python(applied_state_definitions)
        known_state_ids = {state.state_id for state in states}
        states.extend(state for state in applied_states if state.state_id not in known_state_ids)
    # INVARIANT: persisted, bound Phase 2B mechanisms are authoritative. Audit
    # recovery is only for legacy drafts without those fields; a missing run
    # artifact must not erase a current State/Program or revive stale semantics.
    persisted = CombatAuthoringDraftV1.model_validate(saved)
    for saved_slot, saved_skill in persisted.skills.items():
        if saved_slot == replacing_skill_slot or saved_skill.typed_mechanic is None:
            continue
        verified_skills.pop(saved_slot, None)
        if authoring_skill_mechanic_status(saved_skill) == "CURRENT":
            verified_skills[saved_slot] = saved_skill.typed_mechanic
    if persisted.typed_states is not None:
        states = (
            list(persisted.typed_states)
            if authoring_states_binding_fingerprint(persisted) == persisted.typed_states_binding_fingerprint
            else []
        )
    concept = concept_ir_from_payload(saved["core_concept"])
    resource_ids = {resource.resource_id for resource in concept.resources}
    namespace_conflicts = sorted({state.state_id for state in states}.intersection(resource_ids))
    if namespace_conflicts:
        # WHY: legacy Stage B records could declare a Stage A Resource as a
        # State. Keep the IDs in diagnostics, but do not pass those invalid
        # declarations into the scoped compiler's State symbol table: a typed
        # ResourceReference with the same text ID must remain resolvable as a
        # Resource, while any StateReference to it must still fail closed.
        blocked_state_ids = set(namespace_conflicts)
        states = [state for state in states if state.state_id not in blocked_state_ids]
    mechanic_program = applied_mechanic_program or source.get("mechanic_program")
    if persisted.typed_mechanic_program is not None:
        mechanic_program = (
            persisted.typed_mechanic_program.model_dump(mode="json")
            if authoring_mechanic_program_status(persisted) == "CURRENT"
            else None
        )
    if replacing_skill_slot is not None and isinstance(mechanic_program, Mapping):
        # A replacement drops only compiler-owned rules for the replaced slot;
        # other accepted skill proposals remain part of the cumulative program.
        prefix = f"{replacing_skill_slot}_reactive_damage_"
        program_copy = copy.deepcopy(dict(mechanic_program))
        removed_rule_ids = {
            item.get("rule_id")
            for item in program_copy.get("rules", [])
            if isinstance(item, Mapping)
            and isinstance(item.get("rule_id"), str)
            and item["rule_id"].startswith(prefix)
        }
        program_copy["rules"] = [
            item for item in program_copy.get("rules", [])
            if not isinstance(item, Mapping) or item.get("rule_id") not in removed_rule_ids
        ]
        used_parameters = set()
        for rule in program_copy["rules"]:
            if not isinstance(rule, Mapping):
                continue
            for operation in rule.get("operations", []):
                effect = operation.get("effect") if isinstance(operation, Mapping) else None
                parameter_id = effect.get("amount_parameter_id") if isinstance(effect, Mapping) else None
                if isinstance(parameter_id, str):
                    used_parameters.add(parameter_id)
        program_copy["parameters"] = [
            item for item in program_copy.get("parameters", [])
            if not isinstance(item, Mapping)
            or not isinstance(item.get("parameter_id"), str)
            or not item["parameter_id"].startswith(prefix)
            or item["parameter_id"] in used_parameters
        ]
        mechanic_program = program_copy
    state_creation_paths = []
    blocked_state_creation_paths = []
    for source_slot, source_skill in verified_skills.items():
        groups = [(None, source_skill.actions), *((mode.name, mode.actions) for mode in source_skill.modes)]
        for mode_name, actions in groups:
            for index, action in enumerate(actions):
                if action.kind != "state_apply":
                    continue
                if action.reference_id in namespace_conflicts:
                    blocked_state_creation_paths.append({
                        "state_id": action.reference_id,
                        "slot": source_slot,
                        "field_path": f"skills.{source_slot}.actions[{index}].state",
                        "reason": "该标识同时属于 Stage A Resource 与 State 命名空间；不能作为状态来源使用。",
                    })
                    continue
                path = _optional_r_runtime_state_creator(action, source_slot, mode_name, states)
                if path is not None:
                    state_creation_paths.append({
                        "state_id": path["state_id"],
                        "slot": path["slot"],
                        "mode": path["mode"],
                        "timing_intent": MACHINE_EVENT_TO_SKILL_TIMING_INTENT.get(path["machine_event"]),
                        "target": path["target"],
                        "owner_scope": path["owner_scope"],
                        "state_type": "target_mark" if path["owner_scope"] == "target" else "qualification",
                        "lifecycle": path["lifecycle"],
                        "expires_on_intent": MACHINE_EVENT_TO_SKILL_TIMING_INTENT.get(path["expires_on"]),
                        "field_path": f"skills.{source_slot}.actions[{index}]",
                    })
                elif action.reference_id in {state.state_id for state in states}:
                    blocked_state_creation_paths.append({
                        "state_id": action.reference_id, "slot": source_slot,
                        "field_path": f"skills.{source_slot}.actions[{index}].timing_intent",
                        "timing_intent": MACHINE_EVENT_TO_SKILL_TIMING_INTENT.get(action.machine_event),
                        "reason": "此创建动作不满足 Stage B 技能槽事件约束或通用 Runtime 可接收事件。",
                    })
    return SimpleNamespace(skills=verified_skills, states=states, state_creation_paths=state_creation_paths,
                           blocked_state_creation_paths=blocked_state_creation_paths,
                           state_namespace_conflicts=namespace_conflicts,
                           mechanic_program=mechanic_program,
                           source_validation_error=source_validation_error)


def _authoring_skill_mechanic_contract(concept: Any, slot: str) -> dict[str, Any]:
    """Project semantic timing and resource permissions for one skill slot."""
    shared = stage_b_mechanic_intent_contract(concept)
    permissions = [{**binding, "can_gain": slot in binding["gained_by_slots"], "can_spend": slot in binding["spent_by_slots"]} for binding in shared["resource_bindings"]]
    combinations = []
    runtime_effect_kinds = set()
    supported_state_expiry_intents = [
        item["intent"] for item in shared["timing_intents"]
    ]
    if slot == "r":
        supported_state_expiry_intents = [
            MACHINE_EVENT_TO_SKILL_TIMING_INTENT[event]
            for event in OPTIONAL_R_EVENT_LOWERING
            if event in MACHINE_EVENT_TO_SKILL_TIMING_INTENT
        ]
    for row in shared["combinations"]:
        if slot not in row["slots"] or row["consumer"] == "intent_only" or row["consumer"].endswith("_intent"):
            continue
        runtime_effect_kinds.update(row["kind"])
        kinds = [kind for kind in row["kind"] if not (
            (kind == "resource_gain" and not any(item["can_gain"] for item in permissions))
            or (kind == "resource_spend" and not any(item["can_spend"] for item in permissions))
        )]
        if kinds:
            combinations.append({**row, "kind": kinds})
    return {
        "slot": slot, "required_status": "DEFINED", "resource_independent_allowed": True,
        "resource_permissions": permissions, "intent_combinations": combinations,
        "runtime_effect_kinds": sorted(runtime_effect_kinds),
        "supported_state_expiry_intents": supported_state_expiry_intents,
        "scope": "只设计本槽，Stage A 和其他技能保持不变；历史 NO_SKILL 不禁止本次设计。",
        "design_paths": [
            "不使用核心资源，提供具有明确输入、冷却或限制的独立实际效果。",
            "仅在 can_gain/can_spend 为 true 时使用对应资源；没有权限时不能挪用资源或扩大槽位绑定。",
            "state 引用必须使用 StateReference，并引用已声明、可创建的状态；状态消费伤害还须有本技能的合法消费动作。",
            "若要求必须依赖未授权资源，报告设计冲突，不能代替用户修改 Stage A。",
            "timing_intent 是语义时机，不是机器事件；编译器按共享契约映射，不得输出 machine_event。",
            "按实际玩法重设计无效部分，保留有效效果；不靠改枚举、空触发、空壳技能或虚构前置来通过。",
        ],
    }


def _skill_mechanic_intent_context(skill: SkillMechanicIRV2) -> dict[str, Any]:
    """Project saved low-level actions back to semantic timing and typed refs."""

    def project_action(action: SkillActionIRV2) -> dict[str, Any]:
        result = action.model_dump(mode="json")
        machine_event = result.pop("machine_event", None)
        result["timing_intent"] = MACHINE_EVENT_TO_SKILL_TIMING_INTENT.get(machine_event)
        if action.kind in {"resource_gain", "resource_spend"}:
            identifier = result.pop("reference_id", None)
            if identifier:
                result["resource"] = {"namespace": "resource", "id": identifier}
        elif action.kind in {"state_apply", "state_consume", "state_clear"}:
            identifier = result.pop("reference_id", None)
            if identifier:
                result["state"] = {"namespace": "state", "id": identifier}
        if action.kind == "damage":
            condition_state_id = result.pop("condition_state_id", None)
            if condition_state_id:
                result["condition_state"] = {"namespace": "state", "id": condition_state_id}
        result["runtime_mapping_status"] = "MAPPED" if result.get("timing_intent") else "UNMAPPED"
        return result

    payload = skill.model_dump(mode="json")
    payload["actions"] = [project_action(action) for action in skill.actions]
    payload["modes"] = [
        {**mode.model_dump(mode="json", exclude={"actions"}),
         "actions": [project_action(action) for action in mode.actions]}
        for mode in skill.modes
    ]
    return payload


def _state_mechanic_intent_context(state: StateMechanicIRV2) -> dict[str, Any]:
    payload = state.model_dump(mode="json")
    state_id = payload.pop("state_id")
    payload["state"] = {"namespace": "state", "id": state_id}
    expires_on = payload.pop("expires_on", None)
    if expires_on is not None:
        payload["expires_on_intent"] = MACHINE_EVENT_TO_SKILL_TIMING_INTENT.get(expires_on)
    return payload


def _append_reactive_damage_review_text(
    skill_payload: Mapping[str, Any],
    source_intent: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Keep generic event effects readable in the existing text-only draft UI."""

    result = copy.deepcopy(dict(skill_payload))
    skill = source_intent.get("skill") if isinstance(source_intent, Mapping) else None
    reactive_items = skill.get("reactive_damage") if isinstance(skill, Mapping) else None
    if not isinstance(reactive_items, list):
        return result
    slot_labels = {
        "basic_attack": "普通攻击",
        "passive": "被动",
        "e": "E",
        "q": "Q",
        "support": "Support",
        "r": "R",
    }
    target_labels = {
        "self": "自身",
        "enemy": "当前敌人",
        "selected_enemy": "选定敌人",
        "all_enemies": "全体敌人",
        "ally": "队友",
        "next_ally": "下一位队友",
        "partner": "关联目标",
        "team": "全队",
    }
    state_names: dict[str, str] = {}
    definitions = source_intent.get("state_definitions", []) if isinstance(source_intent, Mapping) else []
    if isinstance(definitions, list):
        for definition in definitions:
            state = definition.get("state") if isinstance(definition, Mapping) else None
            if isinstance(state, Mapping) and isinstance(state.get("id"), str):
                name = definition.get("name")
                if isinstance(name, str) and name.strip():
                    state_names[state["id"]] = name.strip()
    actions = result.setdefault("actions", [])
    if not isinstance(actions, list):
        actions = []
        result["actions"] = actions
    for reactive in reactive_items:
        if not isinstance(reactive, Mapping):
            continue
        state = reactive.get("state")
        state_id = state.get("id") if isinstance(state, Mapping) else None
        state_name = state_names.get(state_id, "指定状态")
        source_slots = reactive.get("source_skill_slots", [])
        sources = "、".join(slot_labels.get(item, item) for item in source_slots if isinstance(item, str))
        trigger_text = reactive.get("trigger_text")
        target = target_labels.get(reactive.get("target"), "指定目标")
        if not isinstance(trigger_text, str) or not sources:
            continue
        consumption = "并清除状态" if reactive.get("consume_state") is True else "，状态保留"
        summary = f"条件伤害：{trigger_text}；{sources}命中时，持有「{state_name}」则对{target}造成伤害{consumption}。"
        if summary not in actions:
            actions.append(summary)
    return result


@dataclass(frozen=True)
class _ValidatedAuthoringSkillProposal:
    """Compiled preview plus the typed source that produced it."""

    compiled: CombatAuthoringSkillIRV1
    source_intent: Mapping[str, Any] | None = None
    state_definitions: tuple[StateMechanicIRV2, ...] = ()
    mechanic_program: Any = None

    @property
    def slot(self) -> str:
        return self.compiled.slot

    @property
    def skill(self) -> Any:
        return self.compiled.skill

    def model_dump(self, **kwargs: Any) -> dict[str, Any]:
        return self.compiled.model_dump(**kwargs)


def _intent_action_for_legacy_path(source_intent: Mapping[str, Any], path: str) -> Mapping[str, Any] | None:
    skill = source_intent.get("skill")
    if not isinstance(skill, Mapping):
        return None
    match = re.search(r"modes\[(\d+)\]\.actions\[(\d+)\]|actions\[(\d+)\]", path)
    if not match:
        return None
    if match.group(1) is not None:
        modes = skill.get("modes")
        mode_index, action_index = int(match.group(1)), int(match.group(2))
        if not isinstance(modes, list) or mode_index >= len(modes) or not isinstance(modes[mode_index], Mapping):
            return None
        actions = modes[mode_index].get("actions")
    else:
        action_index = int(match.group(3))
        actions = skill.get("actions")
    if not isinstance(actions, list) or action_index >= len(actions):
        return None
    action = actions[action_index]
    return action if isinstance(action, Mapping) else None


def _intent_field_path(path: str, slot: str, source_intent: Mapping[str, Any]) -> str:
    prefix = f"skills.{slot}"
    path = "skill" + path[len(prefix):] if path.startswith(prefix) else path
    if path.endswith(".machine_event"):
        return path[:-len("machine_event")] + "timing_intent"
    if path.endswith(".reference_id"):
        action = _intent_action_for_legacy_path(source_intent, path)
        kind = action.get("kind") if isinstance(action, Mapping) else None
        reference = "resource" if kind in {"resource_gain", "resource_spend"} else "state"
        return path[:-len("reference_id")] + f"{reference}.id"
    if path.endswith(".condition_state_id"):
        return path[:-len("condition_state_id")] + "condition_state.id"
    if path.endswith(".resource") or path.endswith(".state") or path.endswith(".condition_state"):
        return path + ".id"
    return path


def _translate_intent_field_errors(
    error: Exception,
    source_intent: Mapping[str, Any],
    slot: str,
    concept: Any,
    state_ids: set[str],
) -> list[dict[str, Any]]:
    fields = _authoring_skill_field_errors(error, slot)
    resources = {item.resource_id for item in concept.resources}
    translated = []
    for item in fields:
        path = item.get("field_path", "skill")
        source_action = _intent_action_for_legacy_path(source_intent, path)
        rule_code = item.get("rule_code", "CREATIVE_IR_REFERENCE_INVALID")
        translated_path = _intent_field_path(path, slot, source_intent)
        if rule_code == "R_STATE_EXPIRY_NOT_REPRESENTABLE" and isinstance(source_action, Mapping):
            state_reference = source_action.get("state")
            if not isinstance(state_reference, Mapping):
                state_reference = source_action.get("condition_state")
            state_id = state_reference.get("id") if isinstance(state_reference, Mapping) else None
            definitions = source_intent.get("state_definitions", [])
            if isinstance(state_id, str) and isinstance(definitions, list):
                for index, definition in enumerate(definitions):
                    if not isinstance(definition, Mapping):
                        continue
                    declared_state = definition.get("state")
                    if isinstance(declared_state, Mapping) and declared_state.get("id") == state_id:
                        translated_path = f"state_definitions[{index}].expires_on_intent"
                        break
        if isinstance(source_action, Mapping) and rule_code == "STATE_REFERENCE_INVALID":
            state_ref = source_action.get("state")
            identifier = state_ref.get("id") if isinstance(state_ref, Mapping) else None
            if identifier in resources:
                rule_code = "RESOURCE_ID_USED_AS_STATE"
            elif identifier in state_ids and identifier in resources:
                rule_code = "MECHANIC_ID_NAMESPACE_COLLISION"
        translated.append({
            **item,
            "field_path": translated_path,
            "rule_code": rule_code,
            "validation_rule_id": rule_code,
        })
    unique = {}
    for item in translated:
        key = (item["field_path"], item["rule_code"])
        unique.setdefault(key, item)
    return list(unique.values())


def _rethrow_intent_field_errors(
    error: Exception,
    source_intent: Mapping[str, Any],
    slot: str,
    concept: Any,
    state_ids: set[str],
) -> None:
    translated = _translate_intent_field_errors(error, source_intent, slot, concept, state_ids)
    issues = [{"field_path": item["field_path"], "rule_code": item["rule_code"]} for item in translated]
    raise CreativeIRValidationError(
        "CREATIVE_IR_REFERENCE_INVALID",
        [item["field_path"] for item in translated],
        details={"field_errors": translated, "issues": issues},
    ) from None


def _clip_skill_intent_for_diagnostic_parse(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Bound text only so independent mechanism errors remain diagnosable.

    The clipped object is never returned as a proposal or used to persist content.
    """

    candidate = copy.deepcopy(dict(payload))
    skill = candidate.get("skill")
    if not isinstance(skill, dict):
        return candidate
    for key, limit in (("name", 32), ("description", 120), ("trigger", 64)):
        value = skill.get(key)
        if isinstance(value, str) and len(value) > limit:
            skill[key] = value[:limit]
    action_groups = [skill.get("actions", [])]
    modes = skill.get("modes")
    if isinstance(modes, list):
        action_groups.extend(mode.get("actions", []) for mode in modes if isinstance(mode, Mapping))
        for mode in modes:
            if not isinstance(mode, dict):
                continue
            if isinstance(mode.get("name"), str):
                mode["name"] = mode["name"][:24]
            if isinstance(mode.get("condition"), str):
                mode["condition"] = mode["condition"][:80]
    for group in action_groups:
        if not isinstance(group, list):
            continue
        for action in group:
            if not isinstance(action, dict):
                continue
            for key, limit in (("trigger_text", 64), ("detail", 64), ("runtime_gap", 240)):
                value = action.get(key)
                if isinstance(value, str) and len(value) > limit:
                    action[key] = value[:limit]
    for state in candidate.get("state_definitions", []):
        if not isinstance(state, dict):
            continue
        for key, limit in (("name", 24), ("purpose", 80)):
            value = state.get(key)
            if isinstance(value, str) and len(value) > limit:
                state[key] = value[:limit]
    return candidate


def _validate_authoring_skill_proposal(
    run: Any,
    draft: Mapping[str, Any],
    slot: str,
    payload: Any,
    *,
    saved_mechanics: SimpleNamespace | None = None,
) -> _ValidatedAuthoringSkillProposal:
    """Compile semantic intent first, then validate the existing Skill IR contract."""

    if isinstance(payload, Mapping) and payload.get("schema_version") == COMBAT_AUTHORING_SKILL_INTENT_IR_V1:
        concept = concept_ir_from_payload(draft["draft"]["core_concept"])
        context = saved_mechanics if saved_mechanics is not None else _saved_authoring_mechanic_context(run, draft)
        try:
            intent = CombatAuthoringSkillIntentIRV1.model_validate(payload)
        except ValidationError as error:
            state_ids = {state.state_id for state in context.states}
            shape_errors = _translate_intent_field_errors(error, payload, slot, concept, state_ids)
            semantic_errors: list[dict[str, Any]] = []
            diagnostic_payload = _clip_skill_intent_for_diagnostic_parse(payload)
            try:
                diagnostic_intent = CombatAuthoringSkillIntentIRV1.model_validate(diagnostic_payload)
                diagnostic_compiled, diagnostic_states = compile_authoring_skill_intent(
                    diagnostic_intent, concept, existing_states=list(context.states)
                )
                _validate_legacy_authoring_skill_proposal(
                    run,
                    draft,
                    slot,
                    diagnostic_compiled.model_dump(mode="json"),
                    saved_mechanics=SimpleNamespace(
                        skills=context.skills,
                        states=[*context.states, *diagnostic_states],
                        mechanic_program=context.mechanic_program,
                    ),
                )
            except (CreativeIRValidationError, ValidationError) as semantic_error:
                semantic_errors = _translate_intent_field_errors(
                    semantic_error, diagnostic_payload, slot, concept, state_ids
                )
            combined = {(item.get("field_path"), item.get("rule_code")): item for item in [*shape_errors, *semantic_errors]}
            translated = list(combined.values())[:32]
            raise CreativeIRValidationError(
                "CREATIVE_IR_REFERENCE_INVALID",
                [item["field_path"] for item in translated],
                details={"field_errors": translated, "issues": [
                    {"field_path": item["field_path"], "rule_code": item["rule_code"]}
                    for item in translated
                ]},
            ) from None
        if intent.slot != slot:
            raise CreativeIRValidationError("TARGET_SLOT_MISMATCH", ["slot"])
        try:
            compiled, added_states = compile_authoring_skill_intent(
                intent,
                concept,
                existing_states=list(context.states),
            )
        except CreativeIRValidationError as error:
            _rethrow_intent_field_errors(
                error,
                payload,
                slot,
                concept,
                {state.state_id for state in context.states},
            )
        try:
            mechanic_program = compile_reactive_damage_mechanic_program(
                intents={slot: intent.skill},
                compiled_skills={**context.skills, slot: compiled.skill},
                states=[*context.states, *added_states],
                resource_ids={resource.resource_id for resource in concept.resources},
                base_program=context.mechanic_program,
                state_creation_paths=context.state_creation_paths,
                blocked_state_creation_paths=context.blocked_state_creation_paths,
            )
        except CreativeIRValidationError as error:
            _rethrow_intent_field_errors(
                error,
                payload,
                slot,
                concept,
                {state.state_id for state in [*context.states, *added_states]},
            )
        try:
            validated = _validate_legacy_authoring_skill_proposal(
                run,
                draft,
                slot,
                compiled.model_dump(mode="json"),
                saved_mechanics=SimpleNamespace(
                    skills=context.skills,
                    states=[*context.states, *added_states],
                    mechanic_program=mechanic_program,
                ),
            )
        except (CreativeIRValidationError, ValidationError) as error:
            _rethrow_intent_field_errors(
                error,
                payload,
                slot,
                concept,
                {state.state_id for state in [*context.states, *added_states]},
            )
        source_intent = copy.deepcopy(dict(payload))
        return _ValidatedAuthoringSkillProposal(
            compiled=validated,
            source_intent=source_intent,
            state_definitions=tuple(added_states),
            mechanic_program=mechanic_program,
        )

    validated = _validate_legacy_authoring_skill_proposal(
        run, draft, slot, payload, saved_mechanics=saved_mechanics
    )
    return _ValidatedAuthoringSkillProposal(compiled=validated)


def _validate_legacy_authoring_skill_proposal(run: Any, draft: Mapping[str, Any], slot: str, payload: Any, *, saved_mechanics: SimpleNamespace | None = None) -> CombatAuthoringSkillIRV1:
    """Collect independent shape/semantic errors before the one bounded correction.

    A long description must not hide resource/event violations. Diagnostic-only
    projections contain only independently validated actions, retaining an index
    map to the original response. They never become a proposal or fill missing
    content: the complete strict Schema must still pass before returning.
    """
    errors: list[dict[str, Any]] = []
    proposal = None
    try:
        proposal = CombatAuthoringSkillIRV1.model_validate(payload)
    except ValidationError as error:
        errors.extend(_authoring_skill_field_errors(error, slot))
    raw = payload if isinstance(payload, Mapping) else {}
    if raw.get("slot") != slot:
        errors.append({"field_path": "slot", "rule_code": "TARGET_SLOT_MISMATCH", "message": "不能返回其他技能槽。"})
    skill = raw.get("skill") if isinstance(raw.get("skill"), Mapping) else {}
    concept = concept_ir_from_payload(draft["draft"]["core_concept"])
    context = saved_mechanics if saved_mechanics is not None else _saved_authoring_mechanic_context(run, draft)
    path_map: dict[str, str] = {}
    action_adapter = TypeAdapter(SkillActionIRV2)
    runtime_kinds = set(_authoring_skill_mechanic_contract(concept, slot)["runtime_effect_kinds"])
    executable_actions = 0

    def diagnostic_actions(values: Any, source_path: str, diagnostic_path: str) -> list[Any]:
        nonlocal executable_actions
        actions = []
        if not isinstance(values, list):
            return actions
        for index, value in enumerate(values):
            try:
                action = action_adapter.validate_python(value)
            except ValidationError:
                continue  # Already reported by the complete strict Schema above.
            original_path = f"{source_path}[{index}]"
            path_map[f"{diagnostic_path}[{len(actions)}]"] = original_path
            actions.append(action)
            if slot != "r":
                continue
            if action.machine_event is None:
                errors.append({"field_path": original_path + ".machine_event", "rule_code": "R_ACTION_EVENT_REQUIRED", "message": "R 的实际效果需要可执行事件；不能把事件置空或保留未实现的延迟伤害。"})
            if action.kind not in runtime_kinds:
                errors.append({"field_path": original_path + ".kind", "rule_code": "R_ACTION_RUNTIME_UNSUPPORTED", "message": "该动作只有设计意图，当前 Runtime 没有实际效果消费者；不能当作完整 R。"})
            elif action.machine_event is not None:
                executable_actions += 1
            reference = getattr(action, "reference_id", None) or getattr(action, "condition_state_id", None)
            state = next((state for state in context.states if state.state_id == reference), None)
            if state is not None and state.lifecycle == "event_bound" and state.expires_on not in OPTIONAL_R_EVENT_LOWERING:
                errors.append({"field_path": original_path, "rule_code": "R_STATE_EXPIRY_NOT_REPRESENTABLE", "message": "该状态的失效条件无法在当前通用 Runtime 中保真表达；不能伪造生命周期，请改用可执行的设计。"})
        return actions

    main = diagnostic_actions(skill.get("actions"), f"skills.{slot}.actions", f"skills.{slot}.actions")
    modes = []
    for index, mode in enumerate(skill.get("modes", []) if isinstance(skill.get("modes"), list) else []):
        if not isinstance(mode, Mapping) or not isinstance(mode.get("name"), str) or not mode["name"]:
            continue
        actions = diagnostic_actions(mode.get("actions"), f"skills.{slot}.modes[{index}].actions", f"skills.{slot}.modes[{len(modes)}].actions")
        modes.append(SimpleNamespace(name=mode["name"], actions=actions))
    if slot == "r" and executable_actions == 0:
        errors.append({"field_path": "skills.r.actions", "rule_code": "R_EXECUTABLE_EFFECT_REQUIRED", "message": "R 必须至少具备一个有实际 Runtime 消费者的效果，不能只保留名称或触发意图。"})
    mechanics = SimpleNamespace(skills={**context.skills, slot: SimpleNamespace(actions=main, modes=modes)}, states=context.states, mechanic_program=None)
    try:
        validate_mechanics_against_concept(concept, mechanics)
    except CreativeIRValidationError as error:
        # Historical errors in untouched slots remain diagnostics, not blockers
        # for a valid replacement of the explicitly requested skill.
        issues = [issue for issue in error.details.get("issues", []) if issue["field_path"].startswith(f"skills.{slot}.")]
        for issue in issues:
            for diagnostic_path, original_path in path_map.items():
                if issue["field_path"].startswith(diagnostic_path + "."):
                    issue = {**issue, "field_path": original_path + issue["field_path"][len(diagnostic_path):]}
                    break
            safe = CreativeIRValidationError(error.reason_code, [issue["field_path"]], details={"issues": [issue]})
            errors.extend(_safe_creative_ir_field_errors(safe, {"skills": {slot: skill}}))
    if errors:
        unique = {(error["field_path"], error["rule_code"]): error for error in errors}
        field_errors = list(unique.values())[:32]
        raise CreativeIRValidationError("CREATIVE_IR_REFERENCE_INVALID", [error["field_path"] for error in field_errors], details={"field_errors": field_errors, "issues": [{"field_path": error["field_path"], "rule_code": error["rule_code"]} for error in field_errors]})
    assert proposal is not None  # The strict complete Schema passed; diagnostics never supply content.
    return proposal


def _authoring_source_compatibility(
    run: Any,
    record: Any,
    current_character: Any,
) -> dict[str, Any]:
    """Separate safe editor recovery from permission to rebind a Canon source."""

    run_context = getattr(run, "character_context", None)
    if isinstance(run_context, Mapping):
        previous_context = {
            key: value for key, value in run_context.items()
            if key not in {
                _CONTEXT_BUDGET_METADATA_KEY,
                _PROFILE_CONTEXT_METADATA_KEY,
                _PRIVATE_PROFILE_DOCUMENT_KEY,
            }
        }
    else:
        previous_context = {}

    current_context, omitted_fields, _truncated_fields = (
        _compact_character_context_with_diagnostics(current_character.context)
    )
    changes = _source_context_changes(previous_context, current_context)
    previous_kit = getattr(run, "base_kit", None)
    previous_kit = previous_kit if isinstance(previous_kit, Mapping) else {}
    current_kit = current_character.kit if isinstance(current_character.kit, Mapping) else {}
    if previous_kit.get("display_name") != current_kit.get("display_name"):
        changes.append({"field_path": "name.display_name", "change_kind": "CHANGED"})
    previous_identity = previous_kit.get("combat_identity")
    current_identity = current_kit.get("combat_identity")
    previous_identity = previous_identity if isinstance(previous_identity, Mapping) else {}
    current_identity = current_identity if isinstance(current_identity, Mapping) else {}
    for key in ("element", "combat_profession", "team_role"):
        if previous_identity.get(key) != current_identity.get(key):
            changes.append({
                "field_path": f"combat_identity.{key}",
                "change_kind": "CHANGED",
            })
    changes.sort(key=lambda item: (item["field_path"], item["change_kind"]))

    has_source_snapshot = bool(previous_context) and bool(previous_kit)
    has_unprojected_fields = bool(omitted_fields)
    only_additions = all(item["change_kind"] == "ADDED" for item in changes)
    can_reassociate = (
        has_source_snapshot
        and not has_unprojected_fields
        and only_additions
    )
    if not has_source_snapshot or has_unprojected_fields:
        status = "UNVERIFIABLE"
    elif not only_additions:
        status = "PROFILE_CONFLICT"
    elif changes:
        status = "PROFILE_EXTENDED"
    elif getattr(run, "source_fingerprint", None) == current_character.source_fingerprint:
        status = "MATCH"
    else:
        status = "SOURCE_VERSION_CHANGED"

    formal_design = current_kit.get("authoring_design")
    formal_design = formal_design if isinstance(formal_design, Mapping) else None
    if formal_design is None:
        formal_association = "NO_FORMAL_DESIGN"
    elif _authoring_draft_matches_formal_design(record, current_kit):
        formal_association = "THIS_DRAFT"
    else:
        formal_association = "ANOTHER_DRAFT"

    return {
        "status": status,
        "editor_available": True,
        "can_reassociate": can_reassociate,
        "changed_fields": changes,
        "unverified_current_fields": sorted(omitted_fields),
        "run_source_fingerprint": getattr(run, "source_fingerprint", None),
        "draft_source_fingerprint": getattr(record, "source_fingerprint", None),
        "current_source_fingerprint": current_character.source_fingerprint,
        "run_source_matches_current": (
            getattr(run, "source_fingerprint", None)
            == current_character.source_fingerprint
        ),
        "draft_source_matches_current": (
            getattr(record, "source_fingerprint", None)
            == current_character.source_fingerprint
        ),
        "formal_design_association": formal_association,
        "formal_design_id": formal_design.get("design_id") if formal_design else None,
        "formal_design_source_draft_id": (
            formal_design.get("source_authoring_draft_id") if formal_design else None
        ),
        "formal_design_source_revision": (
            formal_design.get("source_authoring_revision") if formal_design else None
        ),
    }


def _unavailable_authoring_source_compatibility(run: Any, record: Any) -> dict[str, Any]:
    return {
        "status": "UNVERIFIABLE",
        "editor_available": True,
        "can_reassociate": False,
        "changed_fields": [],
        "unverified_current_fields": [],
        "run_source_fingerprint": getattr(run, "source_fingerprint", None),
        "draft_source_fingerprint": getattr(record, "source_fingerprint", None),
        "current_source_fingerprint": None,
        "run_source_matches_current": False,
        "draft_source_matches_current": False,
        "formal_design_association": "UNAVAILABLE",
        "formal_design_id": None,
        "formal_design_source_draft_id": None,
        "formal_design_source_revision": None,
    }


def _character_context_domains(context: Mapping[str, Any]) -> tuple[list[str], list[str]]:
    """Describe only domains backed by nonempty fields in this character record."""

    personality = _has_context_value(context.get("personality"))
    life = context.get("life") if isinstance(context.get("life"), Mapping) else {}
    agent_profile = context.get("agent_profile") if isinstance(context.get("agent_profile"), Mapping) else {}
    narrative = context.get("narrative")
    social_identity = context.get("social_identity")
    combat_context = context.get("combat_context")
    ability = context.get("ability") if isinstance(context.get("ability"), Mapping) else {}
    ability_status = ability.get("status")
    confirmed_ability = (
        isinstance(ability_status, str)
        and ability_status.casefold() not in {"none", "unknown", "unresolved"}
        and _has_context_value(ability)
    )
    identity_present = _has_context_value(context.get("identity")) or _has_context_value(
        context.get("basic_profile")
    )
    daily_life = any(
        _has_context_value(life.get(key))
        for key in ("routine", "hobbies", "current_concerns")
    )
    relationships = _has_context_value(life.get("social_connections")) or _has_context_value(
        social_identity
    )
    expression = _has_context_value(agent_profile)
    motivation = _has_context_value(narrative)
    combat_role = _has_context_value(combat_context) or _has_context_value(context.get("gameplay"))
    weapon_design = _has_context_value(context.get("weapon_design"))
    canon_boundaries = _has_context_value(context.get("canon_constraints"))

    domains = {
        "身份与背景": identity_present,
        "性格与价值观": personality,
        "日常习惯与兴趣": daily_life,
        "语言与表达": expression,
        "人际关系": relationships,
        "动机与叙事": motivation,
        "战斗定位": combat_role,
        "已确认武器设定": weapon_design,
        "已确认能力边界": confirmed_ability,
        "Canon约束": canon_boundaries,
    }
    return (
        [label for label, available in domains.items() if available],
        [label for label, available in domains.items() if not available],
    )


def _creative_context_status(
    character_id: str,
    display_name: str,
    source_fingerprint: str,
    context: Mapping[str, Any],
    private_profile_document: Mapping[str, Any],
) -> dict[str, Any]:
    facts, omitted_sections, truncated_sections = _compact_character_context_with_diagnostics(
        context
    )
    available_domains, missing_domains = _character_context_domains(facts)
    return {
        "schema_version": "combat-character-context-status/1.0",
        "character_id": character_id,
        "display_name": display_name,
        "character_profile_version": _character_profile_version(character_id, context),
        "registry_version": source_fingerprint,
        "structured_sections": sorted(facts),
        "omitted_sections": omitted_sections,
        "truncated_sections": truncated_sections,
        "available_domains": available_domains,
        "missing_domains": missing_domains,
        "private_profile_document": LocalCharacterProfileGuide.metadata_only(
            dict(private_profile_document)
        ),
    }


def _creative_context_trace(authoring_payload: Any) -> dict[str, Any]:
    """Persist provenance metadata without copying sensitive profile text."""

    payload = authoring_payload if isinstance(authoring_payload, Mapping) else {}
    context = payload.get("character_creative_context")
    context = context if isinstance(context, Mapping) else {}
    character = context.get("character")
    character = character if isinstance(character, Mapping) else {}
    sources = context.get("sources")
    sources = sources if isinstance(sources, Mapping) else {}
    profile = sources.get("character_profile")
    profile = profile if isinstance(profile, Mapping) else {}
    private_source = sources.get("private_profile_document")
    private_source = private_source if isinstance(private_source, Mapping) else {}
    user_supplement = sources.get("user_supplement")
    user_supplement = user_supplement if isinstance(user_supplement, Mapping) else {}
    included_sections = list(profile.get("included_sections", []))
    private_profile_used = (
        private_source.get("included_for_operation") is True
        and isinstance(private_source.get("content"), str)
        and bool(private_source.get("content", "").strip())
    )
    human_profile_sections = {
        "personality", "life", "agent_profile", "motivation", "history", "narrative",
        "relationships", "interests", "social_identity", "speech_style",
        "communication_style", "emotional_expression", "aesthetic", "character_hook",
    }
    structured_profile_used = bool(set(included_sections).intersection(human_profile_sections))
    context_source_labels = []
    if structured_profile_used:
        context_source_labels.append("角色结构化档案")
    if private_profile_used:
        context_source_labels.append("本机角色设定指南（非 Canon 参考）")
    return {
        "character_id": character.get("character_id"),
        "source_kind": profile.get("kind"),
        "source_version": profile.get("version"),
        "registry_version": profile.get("registry_version"),
        "included_sections": included_sections,
        "omitted_sections": list(profile.get("omitted_sections", [])),
        "omission_reasons": dict(profile.get("omission_reasons", {})),
        "truncated_sections": list(profile.get("truncated_sections", [])),
        "missing_domains": list(profile.get("missing_domains", [])),
        "creative_context_used": structured_profile_used or private_profile_used,
        "context_source_labels": context_source_labels,
        "private_profile_document_status": private_source.get("status"),
        "private_profile_document_source_version": private_source.get("source_version"),
        "private_profile_document_section_fingerprint": private_source.get("section_fingerprint"),
        "private_profile_document_match_method": private_source.get("match_method"),
        "private_profile_document_included": private_profile_used,
        "private_profile_document_truncated": bool(private_source.get("truncated")),
        "private_profile_document_omitted_unit_count": private_source.get("omitted_unit_count", 0),
        "private_profile_document_excerpt_bytes": private_source.get("excerpt_bytes", 0),
        "user_supplement_present": bool(user_supplement.get("content")),
    }


def _confirmed_identity(base_kit: Mapping[str, Any]) -> dict[str, Any]:
    value = base_kit.get("combat_identity")
    if not isinstance(value, Mapping):
        return {"element": "unresolved", "combat_profession": "unresolved", "team_role": "unresolved"}
    return {
        field: value.get(field, "unresolved")
        for field in ("element", "combat_profession", "team_role")
    }


def _compact_kit_for_stage_a(kit: Mapping[str, Any]) -> dict[str, Any]:
    skills = kit.get("skills") if isinstance(kit.get("skills"), Mapping) else {}
    names: dict[str, Any] = {}
    for slot in ALL_SKILL_SLOTS:
        skill = skills.get(slot)
        if isinstance(skill, Mapping):
            names[slot] = {"status": skill.get("status"), "name": skill.get("name")}
    return {
        "combat_identity": _confirmed_identity(kit),
        "existing_skill_labels": names,
    }


def _concept_digest(concept: CombatSkillKitConceptIRV1 | CombatSkillKitConceptIRV2) -> dict[str, Any]:
    return {
        "combat_identity": concept.combat_identity.model_dump(mode="json"),
        "core_mechanic": concept.core_mechanic.model_dump(mode="json"),
        "resources": [
            {"resource_id": item.resource_id, "name": item.name,
             "gained_by_slots": item.gained_by_slots, "spent_by_slots": item.spent_by_slots}
            for item in concept.resources
        ],
        "normal_rotation": list(concept.normal_rotation),
        "advanced_rotation": list(concept.advanced_rotation),
        "team_synergy": concept.team_synergy.model_dump(mode="json"),
        "design_tradeoffs": list(concept.design_tradeoffs),
    }


def _skill_mechanics_digest(mechanics: CombatSkillKitMechanicIRV1 | CombatSkillKitMechanicIRV2) -> dict[str, Any]:
    def action_summary(action) -> dict[str, Any]:
        result = {
            "kind": action.kind,
            "target": action.target,
            "reference_id": getattr(action, "reference_id", None),
            "unit": getattr(action, "unit", None),
            "detail": action.detail,
        }
        if hasattr(action, "machine_event"):
            result["machine_event"] = action.machine_event
            result["trigger_text"] = action.trigger_text
            if hasattr(action, "state_operation"):
                result["state_operation"] = action.state_operation
            if getattr(action, "condition_state_id", None):
                result["condition_state_id"] = action.condition_state_id
        else:
            result["trigger_text"] = action.trigger
        return result

    return {
        "skills": {
            slot: {
                "status": skill.status,
                "name": skill.name,
                "description": skill.description,
                "input_type": skill.input_type,
                "trigger": skill.trigger,
                "role_in_loop": skill.role_in_loop,
                "activation_cost_mode": getattr(skill, "activation_cost_mode", None),
                "numeric_fields": skill.numeric_fields,
                "actions": [action_summary(action) for action in skill.actions],
                "modes": [
                    {"name": mode.name, "condition": mode.condition,
                     "numeric_fields": mode.numeric_fields,
                     "actions": [action_summary(action) for action in mode.actions]}
                    for mode in skill.modes
                ],
            }
            for slot, skill in mechanics.skills.items()
        },
        "states": [state.model_dump(mode="json") for state in mechanics.states],
        "generic_mechanic_targets": (
            {
                "schema_version": mechanics.mechanic_program.schema_version,
                "parameter_targets": [
                    {"parameter_id": item.parameter_id, "unit": item.unit, "growth_scaled": item.growth_scaled}
                    for item in mechanics.mechanic_program.parameters
                ],
                "rules": [
                    {
                        "rule_id": rule.rule_id,
                        "condition_ids": [item.condition_id for item in rule.conditions],
                        "operation_ids": [item.operation_id for item in rule.operations],
                        "max_triggers": rule.max_triggers,
                    }
                    for rule in mechanics.mechanic_program.rules
                ],
                "state_ids": [item.state_id for item in mechanics.mechanic_program.states],
            }
            if isinstance(mechanics, CombatSkillKitMechanicIRV2) and mechanics.mechanic_program is not None
            else None
        ),
    }


def _bounded_text(value: Any, maximum: int) -> str | None:
    return value[:maximum] if isinstance(value, str) else None


def _bounded_records(value: Any, maximum_count: int) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [_bounded_mapping(item, 1000) for item in value[:maximum_count] if isinstance(item, Mapping)]


def _bounded_mapping(value: Any, maximum_chars: int) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        return {}
    result = copy.deepcopy(dict(value))
    encoded = json.dumps(result, ensure_ascii=False, default=str)
    if len(encoded) <= maximum_chars:
        return result
    summary_keys = (
        "name",
        "description",
        "resource_id",
        "state_id",
        "trigger_id",
        "id",
        "kind",
        "unit",
        "lifecycle",
        "entry_conditions",
        "exit_conditions",
    )
    compact = {key: result[key] for key in summary_keys if key in result}
    return compact


def _effect_summary(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    result: list[dict[str, Any]] = []
    for effect in value[:12]:
        if not isinstance(effect, Mapping):
            continue
        details = effect.get("details")
        detail_summary: dict[str, Any] = {}
        if isinstance(details, Mapping):
            for key in ("multiplier_key", "mechanic", "resource_id", "state_id", "trigger_id", "once_per_action"):
                if key in details:
                    detail_summary[key] = details[key]
        result.append({
            key: effect.get(key)
            for key in ("effect_id", "event", "operation", "target", "amount", "unit")
        } | {"details": detail_summary})
    return result


def _stage_invocation_audit(
    stage: str,
    invocation: ModelInvocationAudit | None,
    *,
    provider: str | None,
    model: str | None,
    response_contract: str,
    output_token_budget: int,
    outcome: str,
) -> dict[str, Any]:
    attempt = invocation.attempts[-1] if invocation and invocation.attempts else None
    return {
        "stage": stage,
        "outcome": outcome,
        "validation_result": "NOT_RUN",
        "final_status": "AWAITING_VALIDATION" if outcome == "SUCCEEDED" else "FAILED",
        "provider": invocation.provider if invocation else provider,
        "model": invocation.model if invocation else model,
        "response_contract": response_contract,
        "contract_version": response_contract,
        "provider_call_status": _provider_call_status(invocation, attempt),
        "provider_http_status": (
            attempt.http_status if attempt and attempt.http_status is not None
            else invocation.provider_status_code if invocation else None
        ),
        "provider_request_id": (
            attempt.provider_request_id if attempt and attempt.provider_request_id
            else invocation.provider_request_id if invocation else None
        ),
        "attempt_count": (
            len(invocation.attempts) if invocation and invocation.attempts
            else invocation.attempts_completed if invocation and invocation.attempts_completed
            else None
        ),
        "retry_count": invocation.retry_count if invocation else None,
        "finish_reason": invocation.finish_reason if invocation else None,
        "latency_ms": round(invocation.latency_ms, 3) if invocation else None,
        "usage": _usage_summary(invocation),
        "output_token_budget": output_token_budget,
    }


def _provider_attempt_count(
    audits: Any,
    *,
    stage: str | None = None,
) -> int:
    """Count persisted provider calls and unresolved call reservations only."""

    if not isinstance(audits, list):
        return 0
    count = 0
    for audit in audits:
        if not isinstance(audit, Mapping):
            continue
        if audit.get("stage") not in _STAGED_PROVIDER_PHASES:
            continue
        if stage is not None and audit.get("stage") != stage:
            continue
        if audit.get("attempt_kind") in {
            "INITIAL_GENERATION", "USER_RESUME", "AI_REPAIR"
        } or audit.get("attempt_id"):
            count += 1
        elif audit.get("provider_call_status") in {"RESPONSE_RECEIVED", "FAILED", "UNKNOWN"}:
            # Pre-v4 attempts have no explicit attempt ID; keep them inside the
            # same limit when an old run is read or explicitly resumed.
            count += 1
    return count


def _tag_provider_attempt(
    audit: Mapping[str, Any],
    *,
    attempt_id: str | None = None,
    attempt_kind: str,
    attempt_index: int,
) -> dict[str, Any]:
    tagged = dict(audit)
    tagged.update({
        "attempt_id": attempt_id or uuid4().hex,
        "attempt_kind": attempt_kind,
        "attempt_index": attempt_index,
        "attempt_state": "COMPLETED",
    })
    if tagged.get("outcome") == "SUCCEEDED":
        tagged.setdefault("validation_result", "PASS")
        tagged.setdefault("final_status", "ACCEPTED")
    elif tagged.get("outcome") == "FAILED":
        tagged.setdefault("validation_result", "NOT_RUN")
        tagged.setdefault("final_status", "FAILED")
    return tagged


def _artifact_audit_reference(artifact: Mapping[str, Any]) -> dict[str, Any]:
    reference = {
        key: artifact[key]
        for key in (
            "diagnostic_artifact_id",
            "diagnostic_artifact_status",
            "diagnostic_artifact_expires_at",
            "diagnostic_artifact_stage",
            "diagnostic_artifact_truncated",
        )
        if key in artifact
    }
    return reference


def _auto_repair_eligible(failure: _StagedGenerationFailure) -> bool:
    """Only repair model-authored contract failures, never provider/code faults."""

    if failure.stage not in _STAGED_PROVIDER_PHASES:
        return False
    if failure.details.get("failure_category") in {
        "provider", "provider_response", "internal_validation", "internal"
    }:
        return False
    if failure.code == "COMBAT_SKILLKIT_AI_FAILED":
        return False
    reason_code = failure.details.get("reason_code", failure.reason_code)
    if reason_code in {
        "PROVIDER_RESPONSE_ENVELOPE_INVALID",
        "PROVIDER_AUTHENTICATION_FAILED",
        "PROVIDER_TIMEOUT",
        "PROVIDER_RATE_LIMITED",
        "PROVIDER_UNAVAILABLE",
        "PROVIDER_CONTEXT_LIMIT",
        "PROVIDER_REFUSAL",
        "PROVIDER_CONFIGURATION_INVALID",
        "PROVIDER_NETWORK_FAILURE",
        "PROVIDER_REQUEST_FAILED",
        "STAGE_VALIDATOR_INTERNAL_ERROR",
    }:
        return False
    return (
        failure.details.get("failure_category") in {
            "schema_validation", "response_contract", "response_truncated"
        }
        or reason_code in {
            "INVALID_JSON",
            "WRONG_TOP_LEVEL_TYPE",
            "EMPTY_COMPLETION",
            "OUTPUT_TRUNCATED",
            "STRUCTURED_OUTPUT_MISSING",
            "COMPACT_IR_CHARACTER_BUDGET_EXCEEDED",
            "STAGE_RESPONSE_SCHEMA_INVALID",
        }
    )


def _response_format_repair_error(failure: _StagedGenerationFailure) -> dict[str, str]:
    reason_code = str(failure.details.get("reason_code", failure.reason_code))
    messages = {
        "INVALID_JSON": (
            "INVALID_JSON",
            "完整的 JSON 对象",
            "无法解析的 JSON 文本",
            "修复 JSON 结构并返回完整阶段对象；不得省略原有有效设计。",
        ),
        "WRONG_TOP_LEVEL_TYPE": (
            "WRONG_TOP_LEVEL_TYPE",
            "JSON 对象",
            "非对象根值",
            "将结果转换为当前阶段契约要求的根对象，不改变设计内容。",
        ),
        "EMPTY_COMPLETION": (
            "EMPTY_COMPLETION",
            "包含当前阶段结果的 JSON 对象",
            "空响应",
            "生成完整当前阶段对象，不返回空内容或解释文字。",
        ),
        "OUTPUT_TRUNCATED": (
            "OUTPUT_TRUNCATED",
            "完整且可解析的 JSON 对象",
            "被截断的响应",
            "根据已有部分修复并补全当前阶段，沿用同一输出预算，不删减有效机制。",
        ),
        "STRUCTURED_OUTPUT_MISSING": (
            "STRUCTURED_OUTPUT_MISSING",
            "结构化 JSON 对象",
            "未提供结构化对象",
            "按当前阶段契约直接返回 JSON 对象。",
        ),
        "COMPACT_IR_CHARACTER_BUDGET_EXCEEDED": (
            "COMPACT_IR_CHARACTER_BUDGET_EXCEEDED",
            "不超过阶段结构化响应上限的 JSON 对象",
            "响应超出字符上限",
            "保留全部机制含义，压缩重复措辞并删除仅有表达冗余的文字。",
        ),
    }
    rule_code, expected, actual_type, guidance = messages.get(
        reason_code,
        (
            "STAGE_RESPONSE_FORMAT_INVALID",
            "符合当前阶段 response_contract 的 JSON 对象",
            "格式未通过校验",
            "按失败阶段和响应契约修复格式，保留所有有效设计内容。",
        ),
    )
    return {
        "field_path": "$root",
        "error_type": "response_format_error",
        "rule_code": rule_code,
        "expected": expected,
        "expected_type": expected,
        "actual_type": actual_type,
        "validation_message": failure.message,
        "message": failure.message,
        "repair_guidance": guidance,
    }


def _validated_payload(value: Any) -> Mapping[str, Any] | None:
    if isinstance(value, Mapping):
        return dict(value)
    dumper = getattr(value, "model_dump", None)
    if callable(dumper):
        payload = dumper(mode="python", exclude_unset=True)
        return payload if isinstance(payload, Mapping) else None
    return None


def _repair_scope_violation_paths(
    stage: str,
    original: Mapping[str, Any] | None,
    repaired: Mapping[str, Any] | None,
    failure_details: Mapping[str, Any],
) -> list[str]:
    """Reject repairs that rewrite valid fields outside diagnosed paths."""

    if not isinstance(original, Mapping) or not isinstance(repaired, Mapping):
        return []
    raw_errors = failure_details.get("field_errors")
    error_paths = [
        item.get("field_path")
        for item in raw_errors
        if isinstance(item, Mapping) and isinstance(item.get("field_path"), str)
    ] if isinstance(raw_errors, list) else []
    if not error_paths:
        raw_paths = failure_details.get("field_paths")
        error_paths = [item for item in raw_paths if isinstance(item, str)] if isinstance(raw_paths, list) else []
    if not error_paths or "$root" in error_paths or "$" in error_paths:
        return ["$root"]

    allowed_paths = [_parse_safe_field_path(path) for path in error_paths]
    violations: list[str] = []

    def path_allowed(path: tuple[Any, ...]) -> bool:
        return any(path[:len(allowed)] == allowed for allowed in allowed_paths)

    def display_path(path: tuple[Any, ...]) -> str:
        result = ""
        for item in path:
            if isinstance(item, int):
                result += f"[{item}]"
            else:
                result = f"{result}.{item}" if result else str(item)
        return result or "$root"

    def compare(before: Any, after: Any, path: tuple[Any, ...]) -> None:
        # Null is permitted for genuinely unsupported design intent, but an
        # automatic repair must not erase an existing event to evade validation.
        if stage == "skill_mechanics" and path and path[-1] == "machine_event" and before is not None and after is None:
            violations.append(display_path(path))
            return
        if before == after or path_allowed(path):
            return
        if isinstance(before, Mapping) and isinstance(after, Mapping):
            for key in before:
                child = (*path, key)
                if key not in after:
                    if not path_allowed(child):
                        violations.append(display_path(child))
                    continue
                compare(before[key], after[key], child)
            for key in after:
                if key not in before:
                    child = (*path, key)
                    if not path_allowed(child):
                        violations.append(display_path(child))
            return
        if isinstance(before, list) and isinstance(after, list):
            if len(before) != len(after) and not path_allowed(path):
                violations.append(display_path(path))
                return
            for index, before_item in enumerate(before):
                child = (*path, index)
                if index >= len(after):
                    if not path_allowed(child):
                        violations.append(display_path(child))
                    continue
                compare(before_item, after[index], child)
            return
        violations.append(display_path(path))

    compare(original, repaired, ())
    if stage == "skill_mechanics":
        violations.extend(
            _shared_binding_scope_violations(original, repaired, error_paths)
        )
    return list(dict.fromkeys(violations))[:32]


def _shared_binding_scope_violations(
    original: Mapping[str, Any],
    repaired: Mapping[str, Any],
    error_paths: list[str],
) -> list[str]:
    original_program = original.get("mechanic_program")
    repaired_program = repaired.get("mechanic_program")
    if not isinstance(original_program, Mapping):
        return []
    original_bindings = original_program.get("feature_bindings")
    if not isinstance(original_bindings, list) or not original_bindings:
        return []
    if not any("mechanic_program.feature_bindings" in path for path in error_paths):
        return []
    if not isinstance(repaired_program, Mapping):
        return ["mechanic_program.feature_bindings"]
    repaired_bindings = repaired_program.get("feature_bindings")
    repaired_bindings = repaired_bindings if isinstance(repaired_bindings, list) else []
    repaired_gaps = repaired_program.get("capability_gaps")
    gap_feature_ids = {
        item.get("feature_id")
        for item in repaired_gaps
        if isinstance(item, Mapping) and isinstance(item.get("feature_id"), str)
    } if isinstance(repaired_gaps, list) else set()
    repaired_rules = repaired_program.get("rules")
    rule_operations: set[tuple[Any, Any]] = set()
    if isinstance(repaired_rules, list):
        for rule in repaired_rules:
            if not isinstance(rule, Mapping):
                continue
            operations = rule.get("operations")
            if not isinstance(operations, list):
                continue
            for operation in operations:
                if isinstance(operation, Mapping):
                    rule_operations.add((rule.get("rule_id"), operation.get("operation_id")))
    violations: list[str] = []
    for index, binding in enumerate(original_bindings):
        if not isinstance(binding, Mapping):
            continue
        feature_id = binding.get("feature_id")
        rule_id = binding.get("rule_id")
        operation_ids = binding.get("operation_ids")
        if not isinstance(feature_id, str) or not isinstance(rule_id, str) or not isinstance(operation_ids, list):
            continue
        matching = next(
            (
                item for item in repaired_bindings
                if isinstance(item, Mapping) and item.get("feature_id") == feature_id
            ),
            None,
        )
        if matching is None:
            if feature_id not in gap_feature_ids or any(
                (rule_id, operation_id) not in rule_operations
                for operation_id in operation_ids
                if isinstance(operation_id, str)
            ):
                violations.append(f"mechanic_program.feature_bindings[{index}]")
            continue
        if matching.get("rule_id") != rule_id or matching.get("operation_ids") != operation_ids:
            violations.append(f"mechanic_program.feature_bindings[{index}]")
    return violations


def _authoring_skill_is_complete(value: Any) -> bool:
    if not isinstance(value, Mapping):
        return False
    if not all(
        isinstance(value.get(key), str) and value.get(key, "").strip()
        for key in ("name", "description", "trigger")
    ):
        return False
    actions = value.get("actions")
    return isinstance(actions, list) and any(
        isinstance(action, str) and action.strip() for action in actions
    )


def _authoring_canon_snapshot(draft: CombatAuthoringDraftV1) -> dict[str, Any]:
    """Freeze the complete editable design, excluding encrypted-artifact pointers and sign-off state."""

    return draft.model_dump(
        mode="json",
        exclude={"source_artifact_id", "finalization", "creative_brief"},
    )


def _authoring_mechanics_from_draft(
    draft: CombatAuthoringDraftV1,
) -> CombatSkillKitMechanicIRV2:
    """Rebuild Stage B solely from the persisted, currently bound Typed IR."""

    skills: dict[str, SkillMechanicIRV2] = {}
    for slot in REQUIRED_SKILL_SLOTS:
        source = draft.skills.get(slot)
        if source is None or source.typed_mechanic is None:
            raise CreativeIRValidationError(
                "AUTHORING_TYPED_SKILL_MISSING",
                [f"skills.{slot}.typed_mechanic"],
            )
        if authoring_skill_mechanic_status(source) != "CURRENT":
            raise CreativeIRValidationError(
                "AUTHORING_TYPED_SKILL_STALE",
                [f"skills.{slot}.typed_mechanic"],
            )
        skills[slot] = source.typed_mechanic

    r_skill = draft.skills.get("r")
    if draft.r_status == "NO_SKILL" and r_skill is None:
        skills["r"] = SkillMechanicIRV2(status="NO_SKILL")
    elif draft.r_status == "DEFINED" and r_skill is not None and r_skill.typed_mechanic is not None:
        if authoring_skill_mechanic_status(r_skill) != "CURRENT":
            raise CreativeIRValidationError(
                "AUTHORING_TYPED_SKILL_STALE",
                ["skills.r.typed_mechanic"],
            )
        skills["r"] = r_skill.typed_mechanic
    else:
        raise CreativeIRValidationError(
            "AUTHORING_R_DECISION_UNRESOLVED",
            ["skills.r", "r_status"],
        )

    if draft.typed_states is None:
        has_typed_state_reference = any(
            getattr(action, "reference_id", None)
            or getattr(action, "condition_state_id", None)
            for skill in skills.values()
            for action in [
                *skill.actions,
                *(nested for mode in skill.modes for nested in mode.actions),
            ]
            if getattr(action, "kind", None) in {"state_apply", "state_consume", "state_clear", "damage"}
        )
        if draft.states or has_typed_state_reference:
            raise CreativeIRValidationError(
                "AUTHORING_TYPED_STATES_MISSING",
                ["typed_states"],
            )
        states = []
    else:
        if authoring_states_binding_fingerprint(draft) != draft.typed_states_binding_fingerprint:
            raise CreativeIRValidationError(
                "AUTHORING_TYPED_STATES_STALE",
                ["typed_states"],
            )
        states = draft.typed_states

    program = draft.typed_mechanic_program
    if program is not None and authoring_mechanic_program_status(draft) != "CURRENT":
        raise CreativeIRValidationError(
            "AUTHORING_TYPED_PROGRAM_STALE",
            ["typed_mechanic_program"],
        )
    try:
        return CombatSkillKitMechanicIRV2.model_validate({
            "schema_version": "combat_skillkit_skill_ir_v2",
            "skills": {
                slot: skill.model_dump(mode="json")
                for slot, skill in skills.items()
            },
            "states": [state.model_dump(mode="json") for state in states],
            "mechanic_program": program.model_dump(mode="json") if program is not None else None,
        })
    except ValidationError as error:
        paths = [
            ".".join(str(part) for part in item.get("loc", ())) or "$root"
            for item in error.errors(include_input=False, include_context=False, include_url=False)[:16]
        ]
        raise CreativeIRValidationError(
            "AUTHORING_TYPED_MECHANICS_INVALID",
            paths or ["skills"],
        ) from None


def _authoring_runtime_gaps(draft: CombatAuthoringDraftV1) -> list[dict[str, str]]:
    """Return explicit Runtime capability gaps; structural inconsistency is separate."""

    gaps: list[dict[str, str]] = []
    if draft.typed_mechanic_program is None:
        gaps.append({
            "field_path": "typed_mechanic_program",
            "rule_code": "GENERIC_MECHANIC_PROGRAM_MISSING",
            "message": "当前设计尚未编译为 Generic Mechanic Program；创作可定稿，但还没有可供 Runtime 验证的规则程序。",
        })
    elif authoring_mechanic_program_status(draft) == "CURRENT":
        for gap in draft.typed_mechanic_program.capability_gaps:
            gaps.append({
                "field_path": f"typed_mechanic_program.capability_gaps.{gap.gap_id}",
                "rule_code": "RUNTIME_CAPABILITY_GAP",
                "message": (
                    f"{gap.intent}；Runtime 缺少 {gap.missing_primitive}，"
                    f"{gap.unrepresented_part} 尚未执行验证。"
                ),
            })

    for slot, skill in draft.skills.items():
        mechanic = skill.typed_mechanic
        if mechanic is None or authoring_skill_mechanic_status(skill) != "CURRENT":
            continue
        groups = [("main", mechanic.actions)]
        groups.extend((mode.name, mode.actions) for mode in mechanic.modes)
        for group, actions in groups:
            for index, action in enumerate(actions):
                if action.machine_event is None:
                    gaps.append({
                        "field_path": f"skills.{slot}.{group}.actions[{index}]",
                        "rule_code": "ACTION_RUNTIME_EVENT_GAP",
                        "message": f"{skill.name or slot} 的“{action.trigger_text}”尚未绑定 Runtime 事件。",
                    })

    if draft.mechanism_gap and not gaps:
        gaps.append({
            "field_path": "mechanism_gap",
            "rule_code": "LEGACY_RUNTIME_GAP_UNCLASSIFIED",
            "message": "历史草稿标记了待验证机制缺口，但没有保留可进一步分类的 Runtime 诊断。",
        })
    return gaps


def _authoring_finalization_issues(draft: CombatAuthoringDraftV1, *, reference_catalog: NumericReferenceCatalog | None = None) -> list[dict[str, str]]:
    issues: list[dict[str, str]] = []
    reference_catalog = reference_catalog or build_authoring_numeric_catalog(draft)
    for slot in draft.missing_slots():
        issues.append({
            "field_path": f"skills.{slot}",
            "rule_code": "FIELD_REQUIRED",
            "message": f"{slot} 技能的名称、说明、触发和动作必须完整。",
        })
    if draft.core_concept is None:
        issues.append({
            "field_path": "core_concept",
            "rule_code": "FIELD_REQUIRED",
            "message": "角色核心玩法构思尚未保存。",
        })
    else:
        try:
            concept_ir_from_payload(dict(draft.core_concept))
        except (CreativeIRValidationError, ValidationError, TypeError, ValueError):
            issues.append({
                "field_path": "core_concept",
                "rule_code": "TYPED_CONCEPT_INVALID",
                "message": "核心玩法只有文本或结构不完整；创作定稿需要一份可读取的 Stage A 结构。",
            })

    for slot in REQUIRED_SKILL_SLOTS:
        skill = draft.skills.get(slot)
        if skill is None or skill.typed_mechanic is None:
            issues.append({
                "field_path": f"skills.{slot}.typed_mechanic",
                "rule_code": "TYPED_MECHANIC_SOURCE_MISSING",
                "message": f"{skill.name if skill else slot} 尚无已保存的结构化技能机制；Runtime GAP 确认不能代替缺失的创作结构。",
            })
        elif authoring_skill_mechanic_status(skill) != "CURRENT":
            issues.append({
                "field_path": f"skills.{slot}.typed_mechanic",
                "rule_code": "TYPED_MECHANIC_SOURCE_STALE",
                "message": f"{skill.name or slot} 的触发或动作文字已与 Typed 机制失去绑定；请先确认该技能结构。",
            })

    r_skill = draft.skills.get("r")
    if draft.r_status == "UNKNOWN":
        issues.append({
            "field_path": "r_status",
            "rule_code": "OPTIONAL_R_DECISION_REQUIRED",
            "message": "请明确 R 为已设计或 NO_SKILL；Runtime GAP 确认不能代替 R 的创作决定。",
        })
    elif draft.r_status == "DEFINED" and (
        r_skill is None
        or r_skill.typed_mechanic is None
        or authoring_skill_mechanic_status(r_skill) != "CURRENT"
    ):
        issues.append({
            "field_path": "skills.r.typed_mechanic",
            "rule_code": "TYPED_MECHANIC_SOURCE_MISSING",
            "message": "已设计的 R 尚无当前 Typed 机制；请先确认 R 的结构化创作内容。",
        })

    has_state_references = any(
        getattr(action, "reference_id", None)
        or getattr(action, "condition_state_id", None)
        for skill in draft.skills.values()
        if skill.typed_mechanic is not None
        for action in [
            *skill.typed_mechanic.actions,
            *(nested for mode in skill.typed_mechanic.modes for nested in mode.actions),
        ]
        if getattr(action, "kind", None) in {"state_apply", "state_consume", "state_clear", "damage"}
    )
    if draft.typed_states is None and (draft.states or has_state_references):
        issues.append({
            "field_path": "typed_states",
            "rule_code": "TYPED_STATES_SOURCE_MISSING",
            "message": "草稿保留了状态说明或状态引用，但没有 Typed State 定义；不能把它当作 Runtime GAP 接受。",
        })
    elif draft.typed_states is not None and (
        authoring_states_binding_fingerprint(draft) != draft.typed_states_binding_fingerprint
    ):
        issues.append({
            "field_path": "typed_states",
            "rule_code": "TYPED_STATES_SOURCE_STALE",
            "message": "Typed State 与当前状态文字不一致；请先重新确认结构化状态定义。",
        })
    if draft.typed_mechanic_program is not None and authoring_mechanic_program_status(draft) != "CURRENT":
        issues.append({
            "field_path": "typed_mechanic_program",
            "rule_code": "TYPED_MECHANIC_PROGRAM_STALE",
            "message": "Generic Mechanic Program 与当前 Typed Skill/State 版本不一致；请重新确认结构化规则。",
        })

    if not any(issue["rule_code"].startswith("TYPED_") for issue in issues):
        try:
            concept = concept_ir_from_payload(dict(draft.core_concept or {}))
            mechanics = _authoring_mechanics_from_draft(draft)
            validate_mechanics_against_concept(concept, mechanics)
        except (CreativeIRValidationError, ValidationError, TypeError, ValueError) as error:
            issues.append({
                "field_path": "typed_mechanics",
                "rule_code": "TYPED_MECHANIC_CONTRACT_INVALID",
                "message": "结构化技能、状态或 Stage A 资源规则之间存在未解决的语义冲突；Runtime GAP 确认不能绕过。",
            })

    numeric = draft.numeric
    if numeric is None:
        issues.append({
            "field_path": "numeric.values",
            "rule_code": "ACCEPTED_NUMERIC_DRAFT_REQUIRED",
            "message": "数值提案还没有保存到作品；先在数值阶段接受并保存。",
        })
    else:
        if not numeric.values and any(target.get("eligible", True) and target.get("required") and target.get("fixed_value") is None for target in reference_catalog.targets.values()):
            issues.append({
                "field_path": "numeric.values",
                "rule_code": "FIELD_REQUIRED",
                "message": "正式设计至少需要一个已保存的数值参数。",
            })
        constellations = {item.id: item for item in numeric.constellations}
        for index in range(1, 7):
            constellation_id = f"C{index}"
            item = constellations.get(constellation_id)
            if item is None or not item.name.strip() or not item.effect.strip():
                issues.append({
                    "field_path": f"numeric.constellations.{constellation_id}",
                    "rule_code": "CONSTELLATION_INCOMPLETE",
                    "message": f"{constellation_id} 需要有正式名称和效果。",
                })
            else:
                for rule_issue in _authoring_constellation_rule_issues(
                    item,
                    include_r=draft.r_status == "DEFINED",
                ):
                    issues.append({
                        "field_path": rule_issue["field_path"],
                        "rule_code": rule_issue["code"],
                        "message": rule_issue["message"],
                    })
        for item in numeric.values:
            if not _authoring_numeric_curve_is_complete(item):
                issues.append({
                    "field_path": f"numeric.values.{item.authoring_id}",
                    "rule_code": "GROWTH_CURVE_INCOMPLETE",
                    "message": f"{item.label} 的成长曲线尚未覆盖等级 1–15。",
                })
        issues.extend(_authoring_numeric_coverage_issues(draft, reference_catalog=reference_catalog))

    r_skill = draft.skills.get("r")
    r_complete = r_skill is not None and _authoring_skill_is_complete(
        r_skill.model_dump(mode="json")
    )
    if draft.r_status == "DEFINED" and not r_complete:
        issues.append({
            "field_path": "skills.r",
            "rule_code": "OPTIONAL_R_INCOMPLETE",
            "message": "R 已标记为已配置，但设计内容不完整。",
        })
    elif draft.r_status == "NO_SKILL" and r_skill is not None:
        issues.append({
            "field_path": "skills.r",
            "rule_code": "OPTIONAL_R_STATUS_CONFLICT",
            "message": "R 已标记为不配置，但草稿仍包含 R 内容；请先明确保留或移除。",
        })
    elif r_skill is not None and not r_complete:
        issues.append({
            "field_path": "skills.r",
            "rule_code": "OPTIONAL_R_INCOMPLETE",
            "message": "R 已有部分内容但尚未完成；补全它或明确设为不配置。",
        })
    return issues


def _authoring_design_matches(
    kit_payload: Mapping[str, Any],
    draft_id: str,
    source_revision: int,
    content_digest: str,
) -> bool:
    design = kit_payload.get("authoring_design")
    return (
        isinstance(design, Mapping)
        and design.get("status") == "CANON_FINALIZED"
        and design.get("source_authoring_draft_id") == draft_id
        and design.get("source_authoring_revision") == source_revision
        and design.get("content_digest") == content_digest
    )


def _authoring_draft_matches_formal_design(record: Any, kit_payload: Mapping[str, Any]) -> bool:
    try:
        draft = CombatAuthoringDraftV1.model_validate(record.payload)
        snapshot_digests = _authoring_snapshot_digests(record.payload, draft)
    except (ValidationError, TypeError, ValueError):
        return False
    source_revision = (
        draft.finalization.source_revision
        if draft.finalization.status == "FINALIZED"
        else record.revision
    )
    if source_revision is None:
        return False
    return any(
        _authoring_design_matches(kit_payload, record.draft_id, source_revision, digest)
        for digest in snapshot_digests
    )


def _authoring_snapshot_digests(
    payload: Mapping[str, Any],
    draft: CombatAuthoringDraftV1,
) -> set[str]:
    """Accept both current and legacy serialized snapshots without weakening identity checks."""

    digests = {_content_sha256(_authoring_canon_snapshot(draft))}
    raw_snapshot = {
        key: copy.deepcopy(value)
        for key, value in payload.items()
        if key not in {"source_artifact_id", "finalization", "creative_brief"}
    }
    digests.add(_content_sha256(raw_snapshot))
    return digests


def _authoring_runtime_source(
    draft: CombatAuthoringDraftV1,
    record: Any,
) -> CombatSkillKitAuthoringSourceV1:
    """Create an exact, versioned link from a compiled Kit to its finalized source."""

    finalization = draft.finalization
    if (
        finalization.status != "FINALIZED"
        or finalization.finalized_revision != record.revision
        or finalization.source_revision is None
        or finalization.design_id is None
        or finalization.content_version is None
        or finalization.content_digest is None
    ):
        raise ValueError("Authoring Draft is not finalized at its current revision")
    return CombatSkillKitAuthoringSourceV1(
        authoring_draft_id=record.draft_id,
        authoring_draft_revision=record.revision,
        source_revision=finalization.source_revision,
        design_id=finalization.design_id,
        content_version=finalization.content_version,
        content_digest=finalization.content_digest,
    )


def _authoring_skill_is_complete(value: Any) -> bool:
    if not isinstance(value, Mapping):
        return False
    if not all(
        isinstance(value.get(key), str) and value.get(key, "").strip()
        for key in ("name", "description", "trigger")
    ):
        return False
    actions = value.get("actions")
    return isinstance(actions, list) and any(
        isinstance(action, str) and action.strip() for action in actions
    )


def _get_generation_run(unit: Any, run_id: str) -> Any:
    try:
        return unit.combat_skillkit_generation_runs.get(run_id)
    except PersistenceRecordNotFoundError:
        raise WebApplicationError(
            "COMBAT_SKILLKIT_RUN_NOT_FOUND",
            "没有找到这项技能组生成任务。",
            status_code=404,
            stage="generation_run",
            retryable=False,
        ) from None


def _resume_state_error(message: str) -> WebApplicationError:
    return WebApplicationError(
        "COMBAT_SKILLKIT_RESUME_STATE_INVALID",
        message,
        status_code=409,
        stage="generation_resume",
        retryable=False,
    )


def _manual_resume_stage_limit(run: Any, stage: str) -> int:
    """Allow one explicit Stage B retry after its initial call and bounded repair.

    Unknown interrupted calls keep the original cap. A resumed Stage B cannot
    reserve another automatic repair, and the total run budget still applies.
    """
    if run.status == "FAILED" and stage == "skill_mechanics" and run.core_proposal is not None:
        return _MAX_PROVIDER_CALLS_PER_STAGE + 1
    return _MAX_PROVIDER_CALLS_PER_STAGE


def _resume_stage(run: Any) -> str:
    if run.current_stage in {"compile", "mechanism_validation"}:
        return "compile"
    if run.numeric_proposal is not None:
        return "compile"
    if run.skill_proposal is not None:
        return "numeric_constellations"
    if run.core_proposal is not None:
        return "skill_mechanics"
    return "core_concept"


def _numeric_proposal_mapping_status(
    proposal: Mapping[str, Any],
    authoring_draft: Mapping[str, Any] | None,
    audits: list[Any] | None = None,
) -> str:
    if not isinstance(authoring_draft, Mapping) or not isinstance(authoring_draft.get("draft"), Mapping):
        return "UNKNOWN"
    draft = authoring_draft["draft"]
    numeric = draft.get("numeric")
    numeric = numeric if isinstance(numeric, Mapping) else {}
    constellation_ids = {
        item.get("id")
        for item in numeric.get("constellations", [])
        if isinstance(item, Mapping) and isinstance(item.get("id"), str)
    }
    if not constellation_ids:
        stage_c = draft.get("stage_c_proposal")
        stage_c_constellations = stage_c.get("constellations", []) if isinstance(stage_c, Mapping) else []
        constellation_ids = {
            item.get("id")
            for item in stage_c_constellations
            if isinstance(item, Mapping) and isinstance(item.get("id"), str)
        }
    constellation_ids.update(
        item.get("id")
        for item in proposal.get("constellations", [])
        if isinstance(item, Mapping) and isinstance(item.get("id"), str)
    )
    try:
        catalog = build_authoring_numeric_catalog(CombatAuthoringDraftV1.model_validate(draft), audits)
        _, errors = catalog.resolve(CombatAuthoringNumericIRV1.model_validate(proposal))
    except ValidationError:
        return "UNMAPPED"
    if errors:
        return "UNMAPPED"
    for item in proposal.get("constellations", []):
        if not isinstance(item, Mapping) or item.get("id") not in constellation_ids:
            return "UNMAPPED"
    return "MAPPED"


def _authoring_constellation_items(
    audit: Mapping[str, Any],
    proposal: Mapping[str, Any],
    audits: list[Any],
    authoring_draft: Mapping[str, Any] | None,
) -> list[dict[str, Any]]:
    """Compare each proposed constellation with its saved base and current content."""

    draft_payload = authoring_draft.get("draft") if isinstance(authoring_draft, Mapping) else None
    draft_payload = draft_payload if isinstance(draft_payload, Mapping) else {}
    numeric = draft_payload.get("numeric")
    numeric = numeric if isinstance(numeric, Mapping) else {}
    current_values = numeric.get("constellations")
    if not isinstance(current_values, list):
        stage_c = draft_payload.get("stage_c_proposal")
        stage_c = stage_c if isinstance(stage_c, Mapping) else {}
        current_values = stage_c.get("constellations")
    current_by_id = {
        item.get("id"): copy.deepcopy(dict(item))
        for item in current_values or []
        if isinstance(item, Mapping) and isinstance(item.get("id"), str)
    }

    base_snapshot = audit.get("proposal_before_payload")
    base_values = base_snapshot.get("constellations") if isinstance(base_snapshot, Mapping) else None
    base_known = isinstance(base_values, list)
    if not base_known:
        # Older runs may lack the proposal's own base snapshot. Reuse another
        # proposal made at the same draft revision when it captured this target.
        expected_revision = audit.get("expected_revision")
        for history in audits:
            if not isinstance(history, Mapping) or history.get("attempt_id") == audit.get("attempt_id"):
                continue
            history_before = history.get("proposal_before_payload")
            history_values = history_before.get("constellations") if isinstance(history_before, Mapping) else None
            if (
                history.get("stage") == "authoring_numeric"
                and history.get("expected_revision") == expected_revision
                and isinstance(history_values, list)
                and (
                    history.get("proposal_scope") in {"constellations", "all"}
                    or history.get("target_constellation_id") in {f"C{index}" for index in range(1, 7)}
                )
            ):
                base_values = history_values
                base_known = True
                break
    base_by_id = {
        item.get("id"): copy.deepcopy(dict(item))
        for item in base_values or []
        if isinstance(item, Mapping) and isinstance(item.get("id"), str)
    }
    resolutions = audit.get("constellation_resolutions")
    resolutions = resolutions if isinstance(resolutions, Mapping) else {}

    items: list[dict[str, Any]] = []
    proposed_values = proposal.get("constellations")
    if not isinstance(proposed_values, list):
        return items
    for raw_proposal in proposed_values:
        if not isinstance(raw_proposal, Mapping):
            continue
        target_id = raw_proposal.get("id")
        if not isinstance(target_id, str) or target_id not in {f"C{index}" for index in range(1, 7)}:
            continue
        proposed = copy.deepcopy(dict(raw_proposal))
        current = current_by_id.get(target_id)
        base = base_by_id.get(target_id)
        decision = resolutions.get(target_id)
        proposed_fields = {field: proposed.get(field, "") for field in ("name", "effect")}
        current_fields = {field: current.get(field, "") if current else "" for field in ("name", "effect")}
        base_fields = {field: base.get(field, "") if base else "" for field in ("name", "effect")}

        if decision == "REJECTED":
            status = "REJECTED"
            conflict_fields: list[str] = []
        elif decision == "KEPT_CURRENT":
            status = "KEPT_CURRENT"
            conflict_fields: list[str] = []
        elif decision == "APPLIED" or current_fields == proposed_fields:
            status = "APPLIED"
            conflict_fields = []
        elif not any(isinstance(value, str) and value.strip() for value in current_fields.values()):
            status = "AVAILABLE"
            conflict_fields = []
        else:
            if base_known:
                conflict_fields = [
                    field for field in ("name", "effect")
                    if current_fields[field]
                    and current_fields[field] != base_fields[field]
                    and current_fields[field] != proposed_fields[field]
                ]
            else:
                conflict_fields = [
                    field for field in ("name", "effect")
                    if current_fields[field] and current_fields[field] != proposed_fields[field]
                ]
            status = "CONFLICT" if conflict_fields else "AVAILABLE"

        items.append({
            "id": target_id,
            "status": status,
            "base_known": base_known,
            "base": base,
            "current": current,
            "proposed": proposed,
            "conflict_fields": conflict_fields,
            "rule_issues": _authoring_constellation_rule_issues(
                proposed,
                include_r=draft_payload.get("r_status") == "DEFINED",
            ),
            "decision": decision if decision in {"APPLIED", "KEPT_CURRENT"} else None,
        })
    return items


def _pending_constellation_modifications(
    audits: Any, authoring_draft: Mapping[str, Any] | None,
) -> list[dict[str, Any]]:
    """Project child mechanism audits for review; they are never parent candidates."""

    if not isinstance(audits, list):
        return []
    current_revision = authoring_draft.get("revision") if isinstance(authoring_draft, Mapping) else None
    result = []
    for audit in reversed(audits):
        if (not isinstance(audit, Mapping) or audit.get("stage") != "authoring_numeric"
            or not isinstance(audit.get("candidate_parent_attempt_id"), str)
            or audit.get("outcome") != "SUCCEEDED" or audit.get("attempt_state") != "COMPLETED"
            or any(audit.get(flag) is True for flag in (
                "candidate_mechanic_applied", "proposal_rejected", "proposal_resolved", "proposal_superseded",
            ))):
            continue
        target_id = audit.get("target_constellation_id")
        parent_id = audit["candidate_parent_attempt_id"]
        parent = _pending_constellation_proposal_candidate(audits, parent_id, target_id)
        before_payload = audit.get("proposal_before_payload")
        after_payload = audit.get("proposal_payload")
        before_items = before_payload.get("constellations", []) if isinstance(before_payload, Mapping) else []
        after_items = after_payload.get("constellations", []) if isinstance(after_payload, Mapping) else []
        if len(before_items) != 1 or len(after_items) != 1:
            continue
        before, after = before_items[0], after_items[0]
        if not isinstance(before, Mapping) or not isinstance(after, Mapping):
            continue
        compatible = (parent is not None and current_revision == audit.get("expected_revision")
                      and parent[2].effect == audit.get("candidate_parent_base_effect"))
        retained = parent[2].model_dump(mode="json") if parent is not None else dict(before)
        result.append({
            "attempt_id": audit.get("attempt_id"), "parent_attempt_id": parent_id,
            "target_id": target_id, "expected_revision": audit.get("expected_revision"),
            "before": copy.deepcopy(dict(before)),
            "after": {**retained, "effect": after.get("effect", "")},
            "compatibility_status": "CURRENT" if compatible else "STALE",
        })
    return result


def _pending_authoring_numeric_proposal(
    audits: Any,
    authoring_draft: Mapping[str, Any] | None = None,
    proposal_scope: str | None = None,
) -> dict[str, Any] | None:
    """Expose the latest durable, successful numeric proposal for recovery."""

    if not isinstance(audits, list):
        return None
    for audit in reversed(audits):
        if not isinstance(audit, Mapping):
            continue
        scope = audit.get("proposal_scope", "all")
        constellation_group = scope == "constellations"
        if (audit.get('stage') == 'authoring_numeric' and scope == 'numbers'
            and proposal_scope in {None, 'numbers'} and (audit.get('outcome') == 'FAILED' or audit.get('numeric_validation_passed') is False)
            and isinstance(audit.get('proposal_payload'), Mapping)
            and not any(audit.get(flag) for flag in ('proposal_rejected', 'proposal_applied', 'proposal_resolved', 'proposal_superseded'))
            and isinstance(authoring_draft, Mapping)):
            numeric = CombatAuthoringNumericIRV1.model_validate(audit['proposal_payload'])
            current_draft = CombatAuthoringDraftV1.model_validate(authoring_draft['draft'])
            if audit.get("repair_target_id"):
                bound, issues, catalog = _numeric_target_repair_validation(
                    current_draft, numeric, audits, audit["repair_target_id"],
                )
            else:
                bound, issues, catalog = _numeric_review_validation(current_draft, numeric, audits)
            dispositions = {rule['parameter_id']: {'status': 'NOT_APPLICABLE', 'reason': rule['reason']}
                            for rule in active_decision_rules(current_draft, audits) if rule['kind'] == 'not_applicable_fixed_cost'}
            next_tasks = []
            for gap in catalog.gaps:
                if gap['rule_code'] not in {'STATE_DECLARATION_HAS_NO_STABLE_ID', 'RESOURCE_LIFECYCLE_UNSUPPORTED', 'UNTYPED_TIMING_RULE'}:
                    continue
                path = gap['field_path']
                source_label = '时间机制'
                if path.startswith('skills.'):
                    source_label = current_draft.skills[path.split('.')[1]].name
                elif path.startswith('states.'):
                    source_label = current_draft.states[int(path.split('.')[1])].split(' · ')[0]
                next_tasks.append(f"{source_label}：{gap['message']}")
            core_limit = str((current_draft.core_concept or {}).get('core_mechanic', {}).get('limitation', ''))
            if re.search(r'Q\s*冷却', core_limit) and 'skill_q_cooldown_seconds' not in catalog.targets:
                next_tasks.append('核心玩法明确 Q 存在冷却，但冷却字段与数值尚未完整声明；应局部补齐，不自动填写秒数。')
            current = authoring_draft['revision'] == audit.get('expected_revision')
            explanation_payload = build_authoring_numeric_explanations(
                current_draft,
                bound,
                audits,
                design_basis=audit.get('proposal_design_basis') if isinstance(audit.get('proposal_design_basis'), Mapping) else None,
                catalog=catalog,
            )
            return {'attempt_id': audit['attempt_id'], 'expected_revision': audit.get('expected_revision'),
                    'target_authoring_id': audit.get('target_authoring_id'), 'target_constellation_id': None,
                    'repair_target_id': audit.get('repair_target_id'),
                    'repair_source_attempt_id': audit.get('repair_source_attempt_id'),
                    'proposal_scope': 'numbers', 'redesign_existing': audit.get('redesign_existing', False),
                    'completion_only': audit.get('completion_only') is True,
                    'numeric': bound.model_dump(mode='json'), 'validation_issues': issues,
                    'mechanic_decisions': build_decision_candidates(current_draft, bound, audit.get('mechanic_decisions', {})),
                    'design_basis_status': explanation_payload['design_basis_status'],
                    'design_basis': explanation_payload['design_basis'],
                    'mechanism_explanations': explanation_payload['parameters'],
                    'overall_assessment': explanation_payload['assessment'],
                    'numeric_entry_dispositions': dispositions,
                    'numeric_draft_saved': audit.get('numeric_draft_saved') is True,
                    'numeric_draft_saved_value_ids': list(audit.get('numeric_draft_saved_value_ids', []))
                    if isinstance(audit.get('numeric_draft_saved_value_ids'), list) else [],
                    'next_design_tasks': list(dict.fromkeys(next_tasks)),
                    'compatibility_status': 'CURRENT' if current else 'STALE',
                    'mapping_status': 'UNMAPPED' if issues else 'MAPPED',
                    'numeric_target_catalog_digest': catalog.digest,
                    'status': 'VALIDATION_FAILED' if issues else 'REVIEW_REQUIRED' if current and audit.get('numeric_validation_passed') else 'STALE'}
        if (
            audit.get("stage") != "authoring_numeric"
            or audit.get("candidate_parent_attempt_id") is not None
            or audit.get("proposal_superseded") is True
            or audit.get("attempt_state") != "COMPLETED"
            or audit.get("outcome") != "SUCCEEDED"
            or (audit.get("proposal_applied") is True and not constellation_group)
            or (audit.get("proposal_resolved") is True and not constellation_group)
            or audit.get("proposal_rejected") is True
            or (
                proposal_scope is not None
                and scope != proposal_scope
            )
        ):
            continue
        proposal = audit.get("proposal_payload")
        expected_revision = audit.get("expected_revision")
        if (
            not isinstance(proposal, Mapping)
            or proposal.get("schema_version") != "combat_authoring_numeric_ir_v1"
            or isinstance(expected_revision, bool)
            or not isinstance(expected_revision, int)
        ):
            return None
        mapping_status = _numeric_proposal_mapping_status(proposal, authoring_draft, audits)
        current_revision = authoring_draft.get("revision") if isinstance(authoring_draft, Mapping) else None
        revision_matches = current_revision == expected_revision
        has_constellation_content = bool(proposal.get("constellations"))
        constellation_items = (
            _authoring_constellation_items(audit, proposal, audits, authoring_draft)
            if has_constellation_content
            else []
        )
        all_constellations_resolved = bool(constellation_items) and all(
            item["status"] in {"APPLIED", "KEPT_CURRENT", "REJECTED"} for item in constellation_items
        )
        all_constellations_applied = bool(constellation_items) and all(
            item["status"] in {"APPLIED", "KEPT_CURRENT"} for item in constellation_items
        )
        if not constellation_group and has_constellation_content and all_constellations_resolved:
            # A finished scoped edit must not hide an older group with other
            # unresolved C items. Its accepted diff remains in audit history.
            continue
        compatible = revision_matches and mapping_status == "MAPPED"
        explanation_payload = None
        validation_issues: list[dict[str, Any]] = []
        if isinstance(authoring_draft, Mapping) and isinstance(authoring_draft.get("draft"), Mapping):
            current_draft = CombatAuthoringDraftV1.model_validate(authoring_draft["draft"])
            numeric_ir = CombatAuthoringNumericIRV1.model_validate(proposal)
            if audit.get("repair_target_id"):
                bound_numeric, validation_issues, catalog = _numeric_target_repair_validation(
                    current_draft, numeric_ir, audits, audit["repair_target_id"],
                )
            else:
                bound_numeric, validation_issues, catalog = _numeric_review_validation(current_draft, numeric_ir, audits)
            explanation_payload = build_authoring_numeric_explanations(
                current_draft,
                bound_numeric,
                audits,
                design_basis=audit.get("proposal_design_basis") if isinstance(audit.get("proposal_design_basis"), Mapping) else None,
                catalog=catalog,
            )
        status = (
            "APPLIED" if all_constellations_applied or audit.get("proposal_applied") is True
            else "RESOLVED" if all_constellations_resolved or audit.get("proposal_resolved") is True
            else "REVIEW_REQUIRED" if constellation_group and mapping_status == "MAPPED"
            else "REVIEW_REQUIRED" if compatible
            else "STALE"
        )
        return {
            "attempt_id": audit.get("attempt_id"),
            "expected_revision": expected_revision,
            "current_draft_revision": current_revision,
            "target_authoring_id": audit.get("target_authoring_id"),
            "target_constellation_id": audit.get("target_constellation_id"),
            "repair_target_id": audit.get("repair_target_id"),
            "repair_source_attempt_id": audit.get("repair_source_attempt_id"),
            "proposal_scope": scope,
            "redesign_existing": audit.get("redesign_existing") is True,
            "completion_only": audit.get("completion_only") is True,
            "numeric": copy.deepcopy(dict(proposal)),
            "validation_issues": validation_issues,
            "compatibility_status": "CURRENT" if compatible else "STALE",
            "mapping_status": mapping_status,
            "numeric_target_catalog_digest": audit.get("numeric_target_catalog_digest"),
            "design_basis_status": explanation_payload["design_basis_status"] if explanation_payload else "NOT_PROVIDED",
            "design_basis": explanation_payload["design_basis"] if explanation_payload else None,
            "mechanism_explanations": explanation_payload["parameters"] if explanation_payload else {},
            "overall_assessment": explanation_payload["assessment"] if explanation_payload else None,
            "numeric_draft_saved": audit.get("numeric_draft_saved") is True,
            "numeric_draft_saved_value_ids": list(audit.get("numeric_draft_saved_value_ids", []))
            if isinstance(audit.get("numeric_draft_saved_value_ids"), list) else [],
            "status": status,
            **({
                "constellation_items": constellation_items,
                "constellation_resolutions": copy.deepcopy(dict(audit.get("constellation_resolutions", {})))
                if isinstance(audit.get("constellation_resolutions"), Mapping) else {},
            } if has_constellation_content else {}),
        }
    return None


def _pending_authoring_skill_proposals(
    audits: Any,
    authoring_draft: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Expose the latest durable, unapplied proposal for each skill slot."""

    if not isinstance(audits, list):
        return []
    current_revision = authoring_draft.get("revision") if isinstance(authoring_draft, Mapping) else None
    latest_by_slot: dict[str, dict[str, Any]] = {}
    for audit in reversed(audits):
        if not isinstance(audit, Mapping):
            continue
        slot = audit.get("target_slot")
        proposal = audit.get("proposal_payload")
        expected_revision = audit.get("expected_revision")
        if (
            audit.get("stage") != "authoring_skill"
            or audit.get("attempt_state") != "COMPLETED"
            or audit.get("outcome") != "SUCCEEDED"
            or audit.get("proposal_applied") is True
            or audit.get("proposal_resolved") is True
            or audit.get("proposal_rejected") is True
            or not isinstance(slot, str)
            or slot in latest_by_slot
            or not isinstance(proposal, Mapping)
            or isinstance(expected_revision, bool)
            or not isinstance(expected_revision, int)
        ):
            continue
        revision_matches = current_revision == expected_revision
        latest_by_slot[slot] = {
            "attempt_id": audit.get("attempt_id"),
            "slot": slot,
            "expected_revision": expected_revision,
            "current_draft_revision": current_revision,
            "skill": copy.deepcopy(dict(proposal)),
            "compatibility_status": "CURRENT" if revision_matches else "STALE",
            "status": "REVIEW_REQUIRED" if revision_matches else "STALE",
        }
    return list(latest_by_slot.values())


def _authoring_name_targets(
    draft: CombatAuthoringDraftV1,
    target_type: str,
    target_id: Any,
) -> list[dict[str, Any]]:
    """Build the minimum current design context for requested name targets."""

    if target_type == "skill_group":
        if target_id is not None:
            raise _request_error("整组技能命名不接受单个 target_id。")
        targets = [
            {"target_id": slot, "name": skill.name, "description": skill.description,
             "trigger": skill.trigger, "actions": list(skill.actions)}
            for slot, skill in draft.skills.items()
            if slot in ALL_SKILL_SLOTS and (slot != "r" or draft.r_status != "NO_SKILL")
        ]
        if not targets:
            raise _request_error("当前草稿没有可命名的技能。")
        return targets
    if target_type == "constellation_group":
        by_id = {
            item.id: item
            for item in (draft.numeric.constellations if draft.numeric is not None else [])
        }
        if isinstance(draft.stage_c_proposal, Mapping):
            stage_items = draft.stage_c_proposal.get("constellations", [])
            if isinstance(stage_items, list):
                for item in stage_items:
                    if (
                        isinstance(item, Mapping)
                        and isinstance(item.get("id"), str)
                        and item.get("id") in {f"C{index}" for index in range(1, 7)}
                    ):
                        by_id.setdefault(item["id"], item)
        targets: list[dict[str, Any]] = []
        for index in range(1, 7):
            target_id = f"C{index}"
            item = by_id.get(target_id)
            if item is None:
                continue
            if isinstance(item, Mapping):
                name, effect = item.get("name", ""), item.get("effect", "")
            else:
                name, effect = getattr(item, "name", ""), getattr(item, "effect", "")
            targets.append({"target_id": target_id, "name": str(name), "effect": str(effect)})
        if not targets:
            raise _request_error("当前草稿没有可命名的 C1–C6 命座。")
        return targets
    if not isinstance(target_id, str):
        raise _request_error("请选择一个明确的技能槽或命座。")
    if target_type == "skill":
        if target_id not in ALL_SKILL_SLOTS or target_id not in draft.skills:
            raise _request_error("所选技能槽不属于当前草稿。")
        if target_id == "r" and draft.r_status == "NO_SKILL":
            raise _request_error("R 技能当前标记为未配置，无需命名。")
        skill = draft.skills[target_id]
        return [{"target_id": target_id, "name": skill.name, "description": skill.description,
                 "trigger": skill.trigger, "actions": list(skill.actions)}]
    if target_type == "constellation":
        if target_id not in {f"C{index}" for index in range(1, 7)}:
            raise _request_error("命座目标必须为 C1–C6。")
        current = next(
            (item for item in (draft.numeric.constellations if draft.numeric else []) if item.id == target_id),
            None,
        )
        if current:
            return [{"target_id": target_id, "name": current.name, "effect": current.effect}]
        stage_c = draft.stage_c_proposal
        items = stage_c.get("constellations", []) if isinstance(stage_c, Mapping) else []
        current_payload = next((item for item in items if isinstance(item, Mapping) and item.get("id") == target_id), None)
        return [{"target_id": target_id,
                 "name": str(current_payload.get("name", "")) if current_payload else "",
                 "effect": str(current_payload.get("effect", "")) if current_payload else ""}]
    raise _request_error("名称提案类型不受支持。")


def _authoring_constellation_group_name_targets(
    draft: CombatAuthoringDraftV1,
    audits: Any,
    authoring_draft: Mapping[str, Any],
) -> tuple[
    list[dict[str, Any]],
    dict[str, str | None],
    dict[str, str],
    dict[str, str],
    dict[str, str],
]:
    """Prefer each latest valid pending C item, then fall back to its saved draft value."""

    saved_by_id: dict[str, Any] = {}
    if draft.numeric is not None:
        saved_by_id = {item.id: item for item in draft.numeric.constellations}
    stage_c = draft.stage_c_proposal
    stage_items = stage_c.get("constellations", []) if isinstance(stage_c, Mapping) else []
    if isinstance(stage_items, list):
        try:
            parsed = CombatAuthoringNumericIRV1.model_validate({
                "schema_version": "combat_authoring_numeric_ir_v1",
                "values": [],
                "constellations": stage_items,
                "rotations": [],
            })
        except ValidationError:
            parsed = None
        if parsed is not None:
            for item in parsed.constellations:
                saved_by_id.setdefault(item.id, item)

    pending_by_id: dict[str, tuple[str, Any]] = {}
    if isinstance(audits, list):
        for audit in reversed(audits):
            if (
                not isinstance(audit, Mapping)
                or audit.get("stage") != "authoring_numeric"
                or audit.get("candidate_parent_attempt_id") is not None
                or audit.get("proposal_scope", "all") not in {"all", "constellations"}
                or audit.get("attempt_state") != "COMPLETED"
                or audit.get("outcome") != "SUCCEEDED"
                or audit.get("proposal_rejected") is True
                or not isinstance(audit.get("proposal_payload"), Mapping)
            ):
                continue
            try:
                proposal = CombatAuthoringNumericIRV1.model_validate(audit["proposal_payload"])
            except ValidationError:
                continue
            projected = _authoring_constellation_items(
                audit,
                proposal.model_dump(mode="json"),
                audits,
                authoring_draft,
            )
            projected_by_id = {item["id"]: item for item in projected}
            attempt_id = audit.get("attempt_id")
            if not isinstance(attempt_id, str):
                continue
            for item in proposal.constellations:
                if item.id in pending_by_id:
                    continue
                review = projected_by_id.get(item.id)
                if (
                    review is None
                    or review.get("status") not in {"AVAILABLE", "CONFLICT"}
                    or review.get("rule_issues")
                    or _pending_constellation_proposal_candidate(audits, attempt_id, item.id) is None
                ):
                    continue
                pending_by_id[item.id] = (attempt_id, item)

    targets: list[dict[str, Any]] = []
    source_attempt_ids: dict[str, str | None] = {}
    original_names: dict[str, str] = {}
    saved_names: dict[str, str] = {}
    unavailable: dict[str, str] = {}
    for index in range(1, 7):
        target_id = f"C{index}"
        saved_item = saved_by_id.get(target_id)
        pending = pending_by_id.get(target_id)
        if pending is not None:
            source_attempt_ids[target_id] = pending[0]
            item = pending[1]
        else:
            source_attempt_ids[target_id] = None
            item = saved_item
        if item is None:
            unavailable[target_id] = "尚无已保存或待审命座内容。"
            continue
        name = item.get("name", "") if isinstance(item, Mapping) else getattr(item, "name", "")
        effect = item.get("effect", "") if isinstance(item, Mapping) else getattr(item, "effect", "")
        saved_name = (
            saved_item.get("name", "") if isinstance(saved_item, Mapping)
            else getattr(saved_item, "name", "") if saved_item is not None
            else ""
        )
        if isinstance(name, str) and name.strip():
            original_names[target_id] = name.strip()
        if isinstance(saved_name, str) and saved_name.strip():
            saved_names[target_id] = saved_name.strip()
        if not isinstance(effect, str) or not effect.strip():
            unavailable[target_id] = "缺少命座机制描述，不能据此生成名称。"
            continue
        targets.append({
            "target_id": target_id,
            "name": str(name),
            "effect": effect,
            "saved_name": str(saved_name),
        })

    return targets, source_attempt_ids, original_names, saved_names, unavailable


def _authoring_name_from_payload(payload: Mapping[str, Any], target_id: str) -> str:
    """Read the display name without changing any stable skill or constellation ID."""

    skills = payload.get("skills")
    skill = skills.get(target_id) if isinstance(skills, Mapping) else None
    if isinstance(skill, Mapping) and isinstance(skill.get("name"), str):
        return skill["name"]
    numeric = payload.get("numeric")
    constellations = numeric.get("constellations") if isinstance(numeric, Mapping) else None
    if isinstance(constellations, list):
        for item in constellations:
            if isinstance(item, Mapping) and item.get("id") == target_id:
                return str(item.get("name", ""))
    stage_c = payload.get("stage_c_proposal")
    constellations = stage_c.get("constellations") if isinstance(stage_c, Mapping) else None
    if isinstance(constellations, list):
        for item in constellations:
            if isinstance(item, Mapping) and item.get("id") == target_id:
                return str(item.get("name", ""))
    return ""


def _replace_authoring_constellation_name(
    payload: dict[str, Any],
    target_id: str,
    name: str,
) -> None:
    """Replace only a saved constellation display name in its existing storage layer."""

    numeric = payload.get("numeric")
    numeric_constellations = numeric.get("constellations") if isinstance(numeric, Mapping) else None
    if isinstance(numeric_constellations, list) and any(
        isinstance(item, Mapping) and item.get("id") == target_id
        for item in numeric_constellations
    ):
        found = False
        updated: list[Any] = []
        for item in numeric_constellations:
            if isinstance(item, Mapping) and item.get("id") == target_id:
                replacement = dict(item)
                replacement["name"] = name
                updated.append(replacement)
                found = True
            else:
                updated.append(item)
        if not found:
            raise _conflict_error(f"{target_id} 已不在当前草稿中。")
        next_numeric = copy.deepcopy(dict(numeric))
        next_numeric["constellations"] = updated
        payload["numeric"] = next_numeric
        return

    stage_c = payload.get("stage_c_proposal")
    if isinstance(stage_c, Mapping):
        constellations = stage_c.get("constellations")
        if not isinstance(constellations, list):
            raise _conflict_error(f"{target_id} 草稿内容结构已变化。")
        found = False
        updated = []
        for item in constellations:
            if isinstance(item, Mapping) and item.get("id") == target_id:
                replacement = dict(item)
                replacement["name"] = name
                updated.append(replacement)
                found = True
            else:
                updated.append(item)
        if not found:
            raise _conflict_error(f"{target_id} 已不在当前草稿中。")
        next_stage_c = copy.deepcopy(dict(stage_c))
        next_stage_c["constellations"] = updated
        payload["stage_c_proposal"] = next_stage_c
        return

    raise _conflict_error(f"{target_id} 不再有可修改的已保存命座。")


def _normalized_authoring_name(value: str) -> str:
    return re.sub(r"[\W_]+", "", value.strip().casefold())


def _looks_like_authoring_name_explanation(value: str) -> bool:
    """Reject clear prose in the display-name field without scoring creative style."""

    text = " ".join(value.split())
    if len(text) >= 28 and any(mark in text for mark in "。！？!?；;"):
        return True
    return len(text) >= 64 and len(text.split()) >= 10


def _skill_name_uses_segment_joiner(name: str) -> bool:
    """Detect joins without modifying the proposed name or other name domains.

    NFKC and format-character removal are detection-only: fullwidth/zero-width
    disguises cannot evade the rule. Apostrophes and ordinary speech punctuation
    are not joiners; Unicode dash variants and explicit separator families are.
    """
    text = "".join(character for character in unicodedata.normalize("NFKC", name) if unicodedata.category(character) != "Cf")
    separators = frozenset("·•・･∙⋅‧⸱‣●./∕⁄\\:∶|¦∣_+=~−")
    for index, character in enumerate(text):
        if character not in separators and unicodedata.category(character) != "Pd":
            continue
        if any(part.isalnum() for part in text[:index]) and any(part.isalnum() for part in text[index + 1:]):
            return True
    return False


def _authoring_name_diversity_warnings(names: list[str]) -> list[str]:
    """Observe repeated forms, without pretending to score language or reject art.

    Three names and a 60% share identify a recurring pattern, rather than a
    single legitimate compound title. Overlapping CJK bigrams are only lexical
    clues; synonym/imagery quality remains model self-review and human choice.
    Provider order and candidate indices remain unchanged.
    """
    if len(names) < 3:
        return []
    warnings: list[str] = []
    threshold = max(3, (len(names) * 3 + 4) // 5)
    compounds = sum(bool(re.fullmatch(r"[^·・]+[·・][^·・]+", name)) for name in names)
    if compounds >= threshold:
        warnings.append("多项候选重复使用 A·B 双段结构；此处仅记录语言形态，可用性以当前硬规则校验为准。")
    counts: dict[str, int] = {}
    for name in names:
        # Count each fragment once per name, so one long name cannot dominate.
        fragments = set(re.findall(r"(?=([\u4e00-\u9fff]{2}))", name))
        for fragment in fragments:
            counts[fragment] = counts.get(fragment, 0) + 1
    repeated = sorted(fragment for fragment, count in counts.items() if count >= threshold)
    if repeated:
        warnings.append(f"多项候选含重复词片段（{'、'.join(repeated[:3])}）；字面不同不一定代表命名构思不同，仅作审阅提示。")
    return warnings


def _authoring_name_quality_warnings(proposal: Mapping[str, Any]) -> list[str]:
    """Read-only group observations apply to skill and constellation name proposals."""
    target_type = proposal.get("target_type")
    if target_type not in {"skill", "skill_group", "constellation", "constellation_group"}:
        return []
    items = proposal.get("items")
    if not isinstance(items, list):
        return []
    warnings: list[str] = []
    all_names: list[str] = []
    for item in items:
        candidates = item.get("candidates") if isinstance(item, Mapping) else None
        if not isinstance(candidates, list):
            continue
        names = [candidate["name"] for candidate in candidates if isinstance(candidate, Mapping) and isinstance(candidate.get("name"), str) and candidate.get("eligibility") != "INVALIDATED"]
        warnings.extend(_authoring_name_diversity_warnings(names))
        all_names.extend(names)
    if target_type in {"skill_group", "constellation_group"}:
        warnings.extend(_authoring_name_diversity_warnings(all_names))
    return list(dict.fromkeys(warnings))


def _rejected_authoring_names(audits: Any, target_type: str, targets: Mapping[str, str]) -> dict[str, list[str]]:
    """Only explicit user rejection is negative evidence, never an unselected option."""
    result: dict[str, list[str]] = {key: [] for key in targets}
    domain = "constellation" if target_type.startswith("constellation") else "skill"
    for audit in audits:
        if not isinstance(audit, Mapping) or audit.get("stage") != "authoring_name" or not str(audit.get("target_type", "")).startswith(domain):
            continue
        for item in (audit.get("proposal_payload") or {}).get("items", []):
            target = item.get("target_id")
            if target not in result:
                continue
            explicit_rejections = audit.get("rejected_names")
            if isinstance(explicit_rejections, Mapping):
                saved_names = explicit_rejections.get(target)
                if isinstance(saved_names, list):
                    result[target].extend(name for name in saved_names if isinstance(name, str))
            if audit.get("proposal_rejected") is True or target in (audit.get("kept_names") or {}):
                result[target].extend(candidate["name"] for candidate in item.get("candidates", []))
    return {key: list(dict.fromkeys(values)) for key, values in result.items()}


def _constellation_name_review_snapshot(
    audit: Mapping[str, Any], target_id: str,
) -> tuple[str | None, str | None, list[str]]:
    """Return the exact source layer, base name, and candidate names for one Cn review."""

    proposal = audit.get("proposal_payload")
    if not isinstance(proposal, Mapping):
        return None, None, []
    target_type = proposal.get("target_type")
    if target_type == "constellation_group":
        sources = audit.get("constellation_source_attempt_ids")
        source_attempt_id = (
            sources.get(target_id)
            if isinstance(sources, Mapping) and target_id in sources
            else audit.get("source_constellation_proposal_attempt_id")
        )
        original_names = audit.get("constellation_original_names")
        if not isinstance(original_names, Mapping):
            original_names = audit.get("original_names")
    elif target_type == "constellation" and audit.get("target_id") == target_id:
        source_attempt_id = audit.get("source_constellation_proposal_attempt_id")
        original_names = audit.get("original_names")
    else:
        return None, None, []

    original_name = original_names.get(target_id) if isinstance(original_names, Mapping) else None
    item = next((
        item for item in proposal.get("items", [])
        if isinstance(item, Mapping) and item.get("target_id") == target_id
    ), None)
    candidates = item.get("candidates", []) if isinstance(item, Mapping) else []
    candidate_names = [
        candidate["name"] for candidate in candidates
        if isinstance(candidate, Mapping) and isinstance(candidate.get("name"), str)
    ] if isinstance(candidates, list) else []
    if source_attempt_id is not None and not isinstance(source_attempt_id, str):
        return None, None, candidate_names
    return source_attempt_id, original_name if isinstance(original_name, str) else None, candidate_names


def _update_constellation_name_review_base(
    audit: dict[str, Any], target_id: str, current_name: str,
) -> None:
    """Advance the review comparison baseline without editing its name candidates."""

    proposal = audit.get("proposal_payload")
    if not isinstance(proposal, Mapping):
        return
    target_type = proposal.get("target_type")
    map_names = ["original_names"]
    if target_type == "constellation_group":
        map_names.append("constellation_original_names")
    for field in map_names:
        values = audit.get(field)
        if isinstance(values, Mapping):
            updated = dict(values)
            updated[target_id] = current_name
            audit[field] = updated


def _update_authoring_name_audit_resolution(audit: dict[str, Any]) -> None:
    """Keep the existing proposal-level completion flags derived from target outcomes."""

    target_ids = set(audit.get("target_ids", []))
    applied = audit.get("applied_names")
    applied_ids = set(applied) if isinstance(applied, Mapping) else set()
    kept = audit.get("kept_names")
    kept_ids = set(kept) if isinstance(kept, Mapping) else set()
    if target_ids and (applied_ids | kept_ids) >= target_ids:
        audit["proposal_resolved"] = True
        audit.setdefault("proposal_resolved_at", datetime.now(timezone.utc).isoformat())
    if target_ids and applied_ids >= target_ids:
        audit["proposal_applied"] = True
        audit.setdefault("applied_draft_revision", audit.get("latest_applied_revision"))
        audit.setdefault("proposal_applied_at", datetime.now(timezone.utc).isoformat())


def _sync_constellation_name_reviews_after_accept(
    audits: list[dict[str, Any]],
    *,
    target_id: str,
    source_attempt_id: str | None,
    before_name: str,
    accepted_name: str,
    old_draft_revision: int,
    new_draft_revision: int,
    accepted_attempt_id: str,
) -> None:
    """Resolve only peer name reviews for the same Cn, source, and base version.

    Different candidate names stay reviewable and are rebased onto the newly
    accepted current name. This avoids turning name acceptance into mechanism
    acceptance or treating a merely similar proposal as the same decision.
    """

    for audit in audits:
        if (
            not isinstance(audit, dict)
            or audit.get("stage") != "authoring_name"
            or audit.get("attempt_id") == accepted_attempt_id
            or audit.get("proposal_rejected") is True
            or audit.get("proposal_superseded") is True
            or audit.get("proposal_resolved") is True
            or audit.get("proposal_applied") is True
        ):
            continue
        latest_revision = audit.get("latest_applied_revision", audit.get("expected_revision"))
        if latest_revision == old_draft_revision and new_draft_revision != old_draft_revision:
            audit["latest_applied_revision"] = new_draft_revision
        elif latest_revision not in {old_draft_revision, new_draft_revision}:
            continue

        peer_source, peer_base, candidate_names = _constellation_name_review_snapshot(audit, target_id)
        if peer_base is None or peer_source != source_attempt_id or peer_base != before_name:
            continue
        applied = audit.get("applied_names")
        applied = dict(applied) if isinstance(applied, Mapping) else {}
        kept = audit.get("kept_names")
        kept = dict(kept) if isinstance(kept, Mapping) else {}
        if target_id in applied or target_id in kept:
            continue

        _update_constellation_name_review_base(audit, target_id, accepted_name)
        if accepted_name in candidate_names:
            applied[target_id] = accepted_name
            audit["applied_names"] = applied
            audit["last_synced_name_acceptance"] = {
                "target_id": target_id,
                "name": accepted_name,
                "source_attempt_id": source_attempt_id,
                "accepted_by_attempt_id": accepted_attempt_id,
                "at": datetime.now(timezone.utc).isoformat(),
            }
            _update_authoring_name_audit_resolution(audit)


def _sync_rejected_constellation_name_reviews(
    audits: list[dict[str, Any]],
    *,
    target_id: str,
    source_attempt_id: str | None,
    before_name: str | None,
    rejected_names: list[str],
    rejected_attempt_id: str,
) -> None:
    """Invalidate only exact names rejected from the same source and base version."""

    if not before_name:
        return
    rejected = list(dict.fromkeys(name for name in rejected_names if isinstance(name, str) and name))
    if not rejected:
        return
    for audit in audits:
        if (
            not isinstance(audit, dict)
            or audit.get("stage") != "authoring_name"
            or audit.get("attempt_id") == rejected_attempt_id
            or audit.get("proposal_rejected") is True
            or audit.get("proposal_superseded") is True
            or audit.get("proposal_resolved") is True
            or audit.get("proposal_applied") is True
        ):
            continue
        peer_source, peer_base, candidate_names = _constellation_name_review_snapshot(audit, target_id)
        if peer_source != source_attempt_id or peer_base != before_name:
            continue
        applied = audit.get("applied_names")
        kept = audit.get("kept_names")
        if (isinstance(applied, Mapping) and target_id in applied) or (isinstance(kept, Mapping) and target_id in kept):
            continue
        overlap = set(candidate_names).intersection(rejected)
        if not overlap:
            continue
        rejected_by_target = audit.get("rejected_names")
        rejected_by_target = dict(rejected_by_target) if isinstance(rejected_by_target, Mapping) else {}
        prior_names = rejected_by_target.get(target_id)
        prior_names = list(prior_names) if isinstance(prior_names, list) else []
        rejected_by_target[target_id] = list(dict.fromkeys([*prior_names, *sorted(overlap)]))
        audit["rejected_names"] = rejected_by_target


def _manual_authoring_name_choices(audits: Any, target_type: str, targets: Mapping[str, str]) -> list[dict[str, Any]]:
    """Carry human edits as explicit review context without applying them implicitly."""
    choices: list[dict[str, Any]] = []
    for audit in audits:
        if not isinstance(audit, Mapping) or audit.get("stage") != "authoring_name":
            continue
        if audit.get("target_type") != target_type:
            continue
        if audit.get("proposal_rejected") is True:
            continue
        for edit in audit.get("manual_name_edits", []):
            if edit.get("target_id") in targets and edit.get("target_id") not in (audit.get("kept_names") or {}):
                choices.append(copy.deepcopy(edit))
    return choices[-12:]


def _audit_name_diagnostics(audit: Mapping[str, Any], target_id: str, name: str) -> list[dict[str, str]]:
    """Old audits without intent provenance retain their original creative contract."""
    if audit.get("naming_intent") not in {item.value for item in NamingIntent}:
        return []
    other_names = []
    for item in (audit.get("proposal_payload") or {}).get("items", []):
        other_names.extend(candidate["name"] for candidate in item.get("candidates", []) if candidate["name"] != name)
    return naming_candidate_diagnostics(
        name, intent=NamingIntent(audit["naming_intent"]),
        original_name=(audit.get("original_names") or {}).get(target_id, ""),
        rejected_names=(audit.get("rejected_names") or {}).get(target_id, []),
        other_names=other_names,
    )


def _assert_audit_name_allowed(audit: Mapping[str, Any], target_id: str, name: str) -> None:
    issues = [item for item in _audit_name_diagnostics(audit, target_id, name) if item["severity"] == "HARD_ERROR"]
    if issues:
        raise WebApplicationError("COMBAT_AUTHORING_NAME_HARD_ERROR", issues[0]["message"], status_code=422,
                                  stage="authoring_name", retryable=False, details={"field_errors": issues, "severity": "HARD_ERROR"})


def _authoring_name_review_projection(audit: Mapping[str, Any]) -> tuple[dict[str, Any], list[dict[str, str]], str]:
    """Annotate current eligibility without rewriting names or saved indices.

    Historical generation policy is provenance, not permission to apply a name
    today. Already-applied names are not reconsidered as pending choices.
    """
    proposal = copy.deepcopy(dict(audit.get("proposal_payload", {})))
    is_skill = proposal.get("target_type") in {"skill", "skill_group"}
    is_constellation = (
        proposal.get("target_type") in {"constellation", "constellation_group"}
        and audit.get("name_policy_version") == _CONSTELLATION_NAME_POLICY_VERSION
    )
    applied_names = audit.get("applied_names", {})
    applied_names = applied_names if isinstance(applied_names, Mapping) else {}
    valid_count = invalid_count = 0
    errors: list[dict[str, str]] = []
    for item_index, item in enumerate(proposal.get("items", [])):
        for candidate_index, candidate in enumerate(item.get("candidates", [])):
            invalid = (is_skill or is_constellation) and _skill_name_uses_segment_joiner(candidate["name"])
            diagnostics = _audit_name_diagnostics(audit, item["target_id"], candidate["name"])
            candidate["quality_diagnostics"] = diagnostics
            hard_issues = [issue for issue in diagnostics if issue["severity"] == "HARD_ERROR"]
            invalid = invalid or bool(hard_issues)
            candidate["eligibility"] = "INVALIDATED" if invalid else "AVAILABLE"
            if invalid:
                label = "命座名" if is_constellation else "技能名"
                candidate["invalidation_reason"] = f"HARD_ERROR：分隔拼接式{label}不符合当前规则，已失效。"
                if hard_issues:
                    candidate["invalidation_reason"] = "HARD_ERROR：" + hard_issues[0]["message"]
                path = f"proposal.items[{item_index}].candidates[{candidate_index}].name"
                if hard_issues:
                    errors.extend({**issue, "field_path": path} for issue in hard_issues)
                else:
                    errors.append({"severity": "HARD_ERROR", "rule_code": _SKILL_NAME_HARD_RULE, "field_path": path, "message": candidate["invalidation_reason"]})
            if item["target_id"] not in applied_names:
                invalid_count += int(invalid)
                valid_count += int(not invalid)
    status = "AVAILABLE"
    if invalid_count:
        status = "PARTIALLY_INVALIDATED" if valid_count else "INVALIDATED"
    return proposal, errors, status


def _sanitize_authoring_name_proposal(
    response: Any,
    *,
    target_type: str,
    target_id: str | None,
    expected_targets: list[dict[str, Any]],
    draft: CombatAuthoringDraftV1,
    check_existing_collisions: bool = True,
    enforce_skill_name_policy: bool = True,
    enforce_constellation_name_policy: bool = False,
    hard_errors: list[dict[str, str]] | None = None,
    naming_intent: NamingIntent = NamingIntent.NEW,
    original_names: Mapping[str, str] | None = None,
    rejected_names: Mapping[str, list[str]] | None = None,
) -> tuple[CombatAuthoringNameIRV1, list[str]]:
    """Keep valid name options and discard only invalid or out-of-scope entries."""

    if not isinstance(response, Mapping):
        raise ValueError("provider response must be an object")
    if response.get("schema_version") != COMBAT_AUTHORING_NAME_IR_V1:
        raise ValueError("provider response used an unexpected name contract")
    if response.get("target_type") != target_type or response.get("target_id") != target_id:
        raise ValueError("provider returned names for a different target scope")
    raw_items = response.get("items")
    if not isinstance(raw_items, list):
        raise ValueError("provider response is missing target items")

    expected_ids = {item["target_id"] for item in expected_targets}
    existing_names = [skill.name for skill in draft.skills.values() if skill.name.strip()]
    if draft.numeric:
        existing_names.extend(item.name for item in draft.numeric.constellations if item.name.strip())
    if isinstance(draft.stage_c_proposal, Mapping):
        stage_c_constellations = draft.stage_c_proposal.get("constellations", [])
        if isinstance(stage_c_constellations, list):
            existing_names.extend(
                str(item.get("name", ""))
                for item in stage_c_constellations
                if isinstance(item, Mapping)
                and isinstance(item.get("name"), str)
                and item.get("name", "").strip()
            )
    existing_normalized = {_normalized_authoring_name(name) for name in existing_names}
    placeholders = {"tbd", "placeholder", "待补充", "待命名", "未命名", "名称", "技能名称", "命座名称"}
    warnings: list[str] = []
    sanitized_items: list[CombatAuthoringNameItemV1] = []
    seen_targets: set[str] = set()
    seen_names: set[str] = set()
    rejected: list[dict[str, str]] = []
    rejected_examples: list[str] = []

    for item_index, raw_item in enumerate(raw_items):
        if not isinstance(raw_item, Mapping):
            warnings.append("已过滤格式无效的目标项。")
            continue
        item_target_id = raw_item.get("target_id")
        if not isinstance(item_target_id, str) or item_target_id not in expected_ids:
            warnings.append("已过滤超出本次目标范围的名称项。")
            continue
        if item_target_id in seen_targets:
            warnings.append("已过滤重复的目标项。")
            continue
        raw_candidates = raw_item.get("candidates")
        if not isinstance(raw_candidates, list):
            warnings.append("已过滤缺少候选列表的目标项。")
            continue

        valid_candidates: list[CombatAuthoringNameCandidateV1] = []
        for candidate_index, raw_candidate in enumerate(raw_candidates[:5]):
            try:
                candidate = CombatAuthoringNameCandidateV1.model_validate(raw_candidate)
            except (ValidationError, TypeError, ValueError):
                warnings.append("已过滤字段不完整或格式无效的候选。")
                continue
            name = candidate.name.strip()
            diagnostics = naming_candidate_diagnostics(
                name, intent=naming_intent,
                original_name=(original_names or {}).get(item_target_id, ""),
                rejected_names=(rejected_names or {}).get(item_target_id, []),
                other_names=[item.name for item in valid_candidates],
                field_path=f"items[{item_index}].candidates[{candidate_index}].name",
            )
            hard_issues = [item for item in diagnostics if item["severity"] == "HARD_ERROR"]
            if hard_issues:
                rejected.extend(hard_issues)
                rejected_examples.append(name)
                continue
            warnings.extend("DESIGN_WARNING：" + item["message"] for item in diagnostics if item["severity"] == "DESIGN_WARNING")
            hard_negative_scope = (
                enforce_skill_name_policy and target_type in {"skill", "skill_group"}
            ) or (
                enforce_constellation_name_policy
                and target_type in {"constellation", "constellation_group"}
            )
            if hard_negative_scope and _skill_name_uses_segment_joiner(name):
                rejected.append({
                    "severity": "HARD_ERROR",
                    "rule_code": _SKILL_NAME_HARD_RULE,
                    "field_path": f"items[{item_index}].candidates[{candidate_index}].name",
                    "message": "命名候选使用了被禁止的词组分隔拼接结构，已拒绝该候选。",
                })
                rejected_examples.append(name)
                continue
            normalized = _normalized_authoring_name(name)
            if (
                not normalized
                or normalized in placeholders
                or re.fullmatch(r"(?:候选|方案|名称|技能|命座)\d+", name)
            ):
                warnings.append("已过滤占位名称。")
                continue
            if _looks_like_authoring_name_explanation(name):
                warnings.append("已过滤明显误填在名称字段中的长篇说明。")
                continue
            if (
                (check_existing_collisions and normalized in existing_normalized)
                or normalized in seen_names
            ):
                warnings.append("已过滤与现有名称或其他候选完全重复的名称。")
                continue
            seen_names.add(normalized)
            valid_candidates.append(candidate)

        if len(raw_candidates) > 5:
            warnings.append("每个目标最多保留五个候选。")
        if not valid_candidates:
            warnings.append("已过滤没有有效名称的目标项。")
            continue
        seen_targets.add(item_target_id)
        if len(valid_candidates) < 3:
            warnings.append(f"{item_target_id} 仅有 {len(valid_candidates)} 个有效构思，选择空间有限；可主动重新生成。")
        sanitized_items.append(CombatAuthoringNameItemV1(
            target_id=item_target_id,
            candidates=valid_candidates,
        ))

    is_group = target_type in {"skill_group", "constellation_group"}
    if is_group and expected_ids - seen_targets:
        warnings.append("部分目标没有返回有效名称候选，其他有效目标仍可单独接受。")
    if hard_errors is not None:
        hard_errors.extend(rejected)
    if not sanitized_items and rejected:
        raise _SkillNameHardNegativeError(rejected, rejected_examples)
    if not sanitized_items or (not is_group and len(sanitized_items) != 1):
        raise ValueError("provider returned no valid candidate for the requested target")
    proposal = CombatAuthoringNameIRV1.model_validate({
        "schema_version": COMBAT_AUTHORING_NAME_IR_V1,
        "target_type": target_type,
        "target_id": target_id,
        "items": [item.model_dump(mode="json") for item in sanitized_items],
    })
    warnings.extend(_authoring_name_quality_warnings(proposal.model_dump(mode="json")))
    return proposal, list(dict.fromkeys(warnings))


def _pending_authoring_name_proposals(
    audits: Any,
    authoring_draft: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Expose saved name-only candidates and their partial-accept state."""

    if not isinstance(audits, list):
        return []
    current_revision = authoring_draft.get("revision") if isinstance(authoring_draft, Mapping) else None
    results: list[dict[str, Any]] = []
    for audit in reversed(audits):
        if (
            not isinstance(audit, Mapping)
            or audit.get("stage") != "authoring_name"
            or audit.get("attempt_state") != "COMPLETED"
            or audit.get("outcome") != "SUCCEEDED"
            or audit.get("proposal_applied") is True
            or audit.get("proposal_resolved") is True
            or audit.get("proposal_rejected") is True
            or audit.get("proposal_superseded") is True
            or not isinstance(audit.get("proposal_payload"), Mapping)
            or isinstance(audit.get("expected_revision"), bool)
            or not isinstance(audit.get("expected_revision"), int)
        ):
            continue
        expected_revision = audit["expected_revision"]
        latest_applied_revision = audit.get("latest_applied_revision", expected_revision)
        source_constellation_attempt_id = audit.get("source_constellation_proposal_attempt_id")
        constellation_source_attempt_ids = audit.get("constellation_source_attempt_ids")
        if (
            audit.get("target_type") == "constellation_group"
            and isinstance(constellation_source_attempt_ids, Mapping)
        ):
            applied_names = audit.get("applied_names")
            applied_names = applied_names if isinstance(applied_names, Mapping) else {}
            kept_names = audit.get("kept_names")
            kept_names = kept_names if isinstance(kept_names, Mapping) else {}
            proposal_payload = audit.get("proposal_payload")
            proposal_items = proposal_payload.get("items", []) if isinstance(proposal_payload, Mapping) else []
            unresolved_ids = [
                item.get("target_id")
                for item in proposal_items
                if isinstance(item, Mapping)
                and isinstance(item.get("target_id"), str)
                and item.get("target_id") not in applied_names
                and item.get("target_id") not in kept_names
            ]
            saved_targets_remain = any(
                constellation_source_attempt_ids.get(target_id) is None
                for target_id in unresolved_ids
            )
            is_current = not saved_targets_remain or current_revision == latest_applied_revision
            for target_id in unresolved_ids:
                source_attempt_id = constellation_source_attempt_ids.get(target_id)
                if source_attempt_id is None:
                    continue
                if not isinstance(source_attempt_id, str) or _pending_constellation_proposal_candidate(
                    audits,
                    source_attempt_id,
                    target_id,
                ) is None:
                    is_current = False
                    break
            if is_current and not saved_targets_remain:
                latest_applied_revision = current_revision
        elif isinstance(source_constellation_attempt_id, str) and isinstance(audit.get("target_id"), str):
            source_is_current = _pending_constellation_proposal_candidate(
                audits,
                source_constellation_attempt_id,
                audit["target_id"],
            ) is not None
            is_current = source_is_current
            if source_is_current:
                latest_applied_revision = current_revision
        else:
            is_current = current_revision == latest_applied_revision
        proposal, current_hard_errors, eligibility_status = _authoring_name_review_projection(audit)
        saved_warnings = audit.get("validation_warnings", [])
        warnings = [warning for warning in saved_warnings if isinstance(warning, str)] if isinstance(saved_warnings, list) else []
        warnings.extend(_authoring_name_quality_warnings(proposal))
        context_trace = audit.get("creative_context_trace")
        context_trace = context_trace if isinstance(context_trace, Mapping) else {}
        included_sections = context_trace.get("included_sections")
        included_sections = included_sections if isinstance(included_sections, list) else []
        missing_domains = context_trace.get("missing_domains")
        missing_domains = missing_domains if isinstance(missing_domains, list) else []
        character_context_used = context_trace.get("creative_context_used")
        if not isinstance(character_context_used, bool):
            character_context_used = bool(set(included_sections).intersection({
                "personality", "life", "agent_profile", "motivation", "history", "narrative",
                "relationships", "interests", "social_identity", "speech_style",
            }))
        context_source_labels = context_trace.get("context_source_labels")
        context_source_labels = (
            [item for item in context_source_labels if isinstance(item, str)]
            if isinstance(context_source_labels, list)
            else []
        )
        private_profile_document_used = bool(
            context_trace.get("private_profile_document_included")
        )
        truncated_sections = context_trace.get("truncated_sections")
        truncated_sections = truncated_sections if isinstance(truncated_sections, list) else []
        private_profile_document_truncated = bool(
            context_trace.get("private_profile_document_truncated")
        )
        results.append({
            "attempt_id": audit.get("attempt_id"),
            "target_type": audit.get("target_type"),
            "target_id": audit.get("target_id"),
            "naming_intent": audit.get("naming_intent"),
            "original_names": copy.deepcopy(audit.get("original_names", {})),
            "source_constellation_proposal_attempt_id": audit.get(
                "source_constellation_proposal_attempt_id"
            ),
            "target_ids": list(audit.get("target_ids", [])),
            "expected_revision": expected_revision,
            "current_draft_revision": current_revision,
            "latest_applied_revision": latest_applied_revision,
            "applied_names": copy.deepcopy(dict(audit.get("applied_names", {})))
            if isinstance(audit.get("applied_names"), Mapping) else {},
            "kept_names": copy.deepcopy(dict(audit.get("kept_names", {})))
            if isinstance(audit.get("kept_names"), Mapping) else {},
            "constellation_source_attempt_ids": copy.deepcopy(dict(constellation_source_attempt_ids))
            if isinstance(constellation_source_attempt_ids, Mapping) else {},
            "constellation_original_names": copy.deepcopy(dict(audit.get("constellation_original_names", {})))
            if isinstance(audit.get("constellation_original_names"), Mapping) else {},
            "constellation_saved_names": copy.deepcopy(dict(audit.get("constellation_saved_names", {})))
            if isinstance(audit.get("constellation_saved_names"), Mapping) else {},
            "unavailable_constellation_targets": copy.deepcopy(dict(audit.get("unavailable_constellation_targets", {})))
            if isinstance(audit.get("unavailable_constellation_targets"), Mapping) else {},
            "validation_warnings": list(dict.fromkeys(warnings)),
            "name_policy_version": audit.get("name_policy_version"),
            "eligibility_policy_version": (
                _CONSTELLATION_NAME_POLICY_VERSION
                if proposal.get("target_type") in {"constellation", "constellation_group"}
                and audit.get("name_policy_version") == _CONSTELLATION_NAME_POLICY_VERSION
                else _SKILL_NAME_POLICY_VERSION
            ),
            "eligibility_status": eligibility_status,
            "hard_errors": [*copy.deepcopy(audit.get("hard_errors", [])), *current_hard_errors],
            "provider_calls_started": audit.get("provider_calls_started"),
            "max_provider_calls": audit.get("max_provider_calls"),
            "character_context_used": character_context_used,
            "missing_context_domains": [str(item) for item in missing_domains if isinstance(item, str)],
            "context_source_labels": context_source_labels,
            "private_profile_document_used": private_profile_document_used,
            "private_profile_document_truncated": private_profile_document_truncated,
            "creative_context_limited": bool(missing_domains or truncated_sections or private_profile_document_truncated),
            "proposal": proposal,
            "compatibility_status": "CURRENT" if is_current else "STALE",
            "status": "REVIEW_REQUIRED" if is_current else "STALE",
        })
    return results


def _generation_run_payload(
    run: Any,
    *,
    diagnostic_artifact_status: str | None = None,
    authoring_draft: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    error = copy.deepcopy(run.error)
    if isinstance(error, Mapping) and diagnostic_artifact_status is not None:
        details = error.get("details")
        if isinstance(details, Mapping):
            updated_details = dict(details)
            updated_details["diagnostic_artifact_status"] = diagnostic_artifact_status
            error["details"] = updated_details
        elif error.get("stage") == "numeric_constellations":
            error["details"] = {"diagnostic_artifact_status": diagnostic_artifact_status}
    return {
        "schema_version": "combat-skillkit-generation-run/2.0",
        "pipeline_version": run.pipeline_version,
        "workflow_mode": (
            "product_workbench_vnext"
            if _PRODUCT_WORKBENCH_SCOPE in run.scope
            else "legacy_full"
        ),
        "run_id": run.run_id,
        "character_id": run.character_id,
        "brief": run.brief,
        "source_fingerprint": run.source_fingerprint,
        "provider": run.provider,
        "model": run.model,
        "status": run.status,
        "current_stage": run.current_stage,
        "stage_status": dict(run.stage_status),
        "core_proposal": copy.deepcopy(run.core_proposal),
        "skill_proposal": copy.deepcopy(run.skill_proposal),
        "numeric_proposal": copy.deepcopy(run.numeric_proposal),
        "authoring_skill_proposals": _pending_authoring_skill_proposals(run.audits, authoring_draft),
        "authoring_numeric_proposal": _pending_authoring_numeric_proposal(run.audits, authoring_draft),
        "authoring_constellation_modifications": _pending_constellation_modifications(run.audits, authoring_draft),
        "authoring_name_proposals": _pending_authoring_name_proposals(run.audits, authoring_draft),
        "recent_authoring_change": _recent_authoring_change(run.audits),
        "final_kit": copy.deepcopy(run.final_kit),
        "error": _safe_stage_error(error),
        "audits": [_safe_stage_details(item) for item in run.audits],
        "cancel_requested": run.cancel_requested,
        "resume_available": (
            run.pipeline_version in {3, _STAGED_PIPELINE_VERSION}
            and run.status in {"FAILED", "INTERRUPTED_UNKNOWN", "CANCELLED"}
            and run.resume_count < 1
            and (
                run.pipeline_version < _AUTO_REPAIR_PIPELINE_VERSION
                or run.current_stage not in _STAGED_PROVIDER_PHASES
                or (
                    _provider_attempt_count(run.audits) < _MAX_PROVIDER_CALLS_PER_RUN
                    and _provider_attempt_count(run.audits, stage=run.current_stage)
                    < _manual_resume_stage_limit(run, run.current_stage)
                )
            )
        ),
        "resume_count": run.resume_count,
        "max_provider_calls": (
            _MAX_PROVIDER_CALLS_PER_STAGE * 2
            if _PRODUCT_WORKBENCH_SCOPE in run.scope
            else _MAX_PROVIDER_CALLS_PER_RUN
            if run.pipeline_version >= _AUTO_REPAIR_PIPELINE_VERSION
            else 3 if run.pipeline_version == 3 else 2
        ),
        "manual_resume_call_limit": 1,
        "created_at": run.created_at,
        "updated_at": run.updated_at,
    }


def _recent_authoring_change(audits: Any) -> dict[str, Any] | None:
    """Expose only the latest accepted authoring proposal with its saved before/after data."""

    if not isinstance(audits, list):
        return None
    for audit in reversed(audits):
        if (
            isinstance(audit, Mapping)
            and audit.get("stage") == "authoring_name"
            and isinstance(audit.get("last_applied_target_id"), str)
            and isinstance(audit.get("last_applied_before"), Mapping)
            and isinstance(audit.get("last_applied_after"), Mapping)
            and isinstance(audit.get("latest_applied_revision"), int)
        ):
            return {
                "stage": "authoring_name",
                "target_type": audit.get("target_type"),
                "target_id": audit["last_applied_target_id"],
                "applied_draft_revision": audit["latest_applied_revision"],
                "applied_at": audit.get("last_applied_at"),
                "before": {"name": audit["last_applied_before"].get("name", "")},
                "after": {"name": audit["last_applied_after"].get("name", "")},
            }
        if (
            isinstance(audit, Mapping)
            and audit.get("stage") == "authoring_numeric"
            and audit.get("proposal_scope") == "constellations"
            and audit.get("last_applied_constellation_id") in {f"C{index}" for index in range(1, 7)}
            and isinstance(audit.get("last_applied_draft_revision"), int)
            and isinstance(audit.get("last_applied_after"), Mapping)
        ):
            before_item = audit.get("last_applied_before")
            after_item = audit["last_applied_after"]
            return {
                "stage": "authoring_numeric",
                "target_slot": None,
                "target_authoring_id": None,
                "target_constellation_id": audit["last_applied_constellation_id"],
                "proposal_scope": "constellations",
                "applied_draft_revision": audit["last_applied_draft_revision"],
                "applied_at": audit.get("last_applied_at"),
                "before": {
                    "values": [],
                    "constellations": [copy.deepcopy(dict(before_item))] if isinstance(before_item, Mapping) else [],
                    "rotations": [],
                },
                "after": {
                    "values": [],
                    "constellations": [copy.deepcopy(dict(after_item))],
                    "rotations": [],
                },
            }
        if (
            not isinstance(audit, Mapping)
            or audit.get("stage") not in {"authoring_skill", "authoring_numeric"}
            or audit.get("proposal_applied") is not True
            or not isinstance(audit.get("proposal_payload"), Mapping)
            or not isinstance(audit.get("applied_draft_revision"), int)
        ):
            continue
        return {
            "stage": audit["stage"],
            "target_slot": audit.get("target_slot"),
            "target_authoring_id": audit.get("target_authoring_id"),
            "target_constellation_id": audit.get("target_constellation_id"),
            "proposal_scope": audit.get("proposal_scope"),
            "applied_draft_revision": audit["applied_draft_revision"],
            "applied_at": audit.get("proposal_applied_at"),
            "before": copy.deepcopy(audit.get("proposal_before_payload"))
            if isinstance(audit.get("proposal_before_payload"), Mapping)
            else None,
            "after": copy.deepcopy(dict(audit["proposal_payload"])),
        }
    return None


def _safe_stage_error(value: Any) -> dict[str, Any] | None:
    if not isinstance(value, Mapping):
        return None
    return {
        "code": _bounded_text(value.get("code"), 128),
        "stage": _bounded_text(value.get("stage"), 128),
        "reason_code": _bounded_text(value.get("reason_code"), 128),
        "message": _bounded_text(value.get("message"), 512),
        "details": _safe_stage_details(value.get("details", {})),
    }


def _safe_stage_details(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        return {}
    allowed = {
        "stage", "outcome",
        "failure_category", "failure_stage", "reason_code", "exception_type",
        "response_contract", "provider", "model", "response_mode",
        "provider_call_status", "provider_http_status", "provider_request_id",
        "request_elapsed_ms", "attempt_count", "retry_count", "finish_reason",
        "usage", "field_errors", "field_paths", "missing_fields", "missing_skills",
        "output_token_budget", "parser_reason_code", "diagnostic_reference",
        "response_character_count", "maximum_response_characters",
        "canon_status", "finding_codes", "context_bytes", "maximum_bytes",
        "field_path", "error_type", "rule_code", "message", "repairability",
        "automatic_repair", "input_tokens", "output_tokens", "total_tokens",
        "expected_type", "actual_type", "missing_growth_targets",
        "expected", "allowed_values", "validation_message", "repair_guidance",
        "validation_rule_id", "rule_code", "error_type", "code", "attempt_id", "request_id",
        "target_slot", "target_authoring_id", "target_constellation_id",
        "target_type", "target_id", "target_ids", "latest_applied_revision",
        "character_id", "source_kind", "source_version", "registry_version", "included_sections",
        "omitted_sections", "omission_reasons", "truncated_sections", "missing_domains", "user_supplement_present",
        "creative_context_used", "context_source_labels",
        "private_profile_document_status", "private_profile_document_source_version",
        "private_profile_document_section_fingerprint", "private_profile_document_match_method",
        "private_profile_document_included", "private_profile_document_truncated",
        "private_profile_document_omitted_unit_count", "private_profile_document_excerpt_bytes",
        "last_applied_target_id", "last_applied_name", "last_applied_at",
        "last_applied_before", "last_applied_after", "last_applied_constellation_id",
        "last_applied_draft_revision", "creative_context_trace",
        "validation_warnings",
        "name_policy_version", "max_provider_calls", "provider_calls_started",
        "hard_errors", "name_provider_attempts", "regeneration_status",
        "name_regeneration_reserved", "severity",
        "proposal_superseded", "superseded_by", "superseded_at",
        "style_theme", "applied_names", "response_artifact_id", "response_artifact_status",
        "proposal_scope", "redesign_existing", "proposal_rejected", "rejected_at",
        "proposal_applied", "proposal_resolved", "proposal_resolved_at",
        "constellation_resolutions", "applied_draft_revision",
        "attempt_kind", "attempt_index", "attempt_state", "automatic_repair_status",
        "contract_version", "validation_result", "final_status", "repair_reason",
        "automatic_repair_reason", "automatic_repair_attempts", "cancelled_before_next_call",
        "repair_field_errors", "repair_exception_type", "failure_code",
        "repair_failure", "diagnostic_reference",
        "source_path", "target_path", "semantic_basis", "operation", "rule",
        "diagnostic_artifact_id", "diagnostic_artifact_status",
        "diagnostic_artifact_expires_at", "diagnostic_artifact_stage",
        "diagnostic_artifact_truncated", "offline_replay_status",
        "offline_replay_reason_code", "offline_replay_provider_call_status",
        "normalization_operations", "source_artifact_id", "source_digest",
        "base_digest", "working_artifact_id", "repair_artifact_id",
        "repair_digest", "repair_revision", "repair_source",
    }
    result: dict[str, Any] = {}
    for key in allowed:
        if key not in value:
            continue
        item = value[key]
        if isinstance(item, str):
            result[key] = item[:256]
        elif isinstance(item, (int, float, bool)) or item is None:
            result[key] = item
        elif isinstance(item, Mapping):
            result[key] = _safe_stage_details(item)
        elif isinstance(item, list):
            result[key] = [
                element[:256] if isinstance(element, str)
                else _safe_stage_details(element) if isinstance(element, Mapping)
                else element if isinstance(element, (int, float, bool)) or element is None
                else "unknown"
                for element in item[:32]
            ]
    return result


def _staged_ai_result(run: Any) -> dict[str, Any]:
    audits = [
        item for item in run.audits
        if isinstance(item, Mapping)
        and item.get("provider_call_status") != "NOT_CALLED"
    ]
    stages = sorted({item.get("stage") for item in audits if isinstance(item.get("stage"), str)})
    usage_by_stage = {
        stage: _sum_stage_usage(
            item.get("usage")
            for item in audits
            if item.get("stage") == stage
        )
        for stage in stages
    }
    last_audit = next(
        (item for item in reversed(run.audits) if isinstance(item, Mapping) and item.get("stage")),
        {},
    )
    return {
        "schema_version": "combat-skillkit-ai-result/2.0",
        "kit": run.final_kit,
        "review_state": "REVIEW_REQUIRED",
        "provider_audit": {
            "provider": run.provider,
            "model": run.model,
            "invocation_id": None,
            "response_contract": last_audit.get("response_contract", COMBAT_SKILLKIT_NUMERIC_IR_V2),
            "usage": _sum_stage_usage(
                item.get("usage") for item in audits
            ),
            "stages": usage_by_stage,
        },
    }


def _sum_stage_usage(usages: Any) -> dict[str, Any] | None:
    values = list(usages)
    if not values:
        return None
    keys = ("input_tokens", "output_tokens", "total_tokens")
    complete = all(isinstance(item, Mapping) and all(item.get(key) is not None for key in keys) for item in values)
    result = {
        key: sum(item[key] for item in values) if complete else None
        for key in keys
    }
    result["complete"] = complete
    return result


def evaluate_combat_skillkit(kit: CombatSkillKitV2) -> dict[str, Any]:
    """Run deterministic schema, lifecycle, source and design checks."""

    findings: list[dict[str, Any]] = []

    def add(code: str, path: str, message: str, suggestion: str, *, blocking: bool = True) -> None:
        findings.append(
            {"code": code, "field_path": path, "blocking": blocking,
             "message": message, "suggestion": suggestion}
        )

    verification = verify_mechanism(kit, _replay_mechanism_scenario)
    if not verification["verified"]:
        add("MECHANISM_VERIFICATION_REQUIRED", "mechanic_program", "机制尚未取得与当前技能版本匹配的完整执行证据。", "声明 Feature → Rule → Operation 映射并运行带预期行为的场景。")
        findings[-1]["approval_only"] = True
    for gap in verification["capability_gaps"]:
        add("MECHANIC_CAPABILITY_GAP", gap.get("field_path") or "mechanic_program", f"机制覆盖存在缺口：{gap.get('gap_id', 'unknown')}。", "补全规则映射、原语或预期行为后重新推演。")
        findings[-1]["approval_only"] = True

    if kit.combat_identity.element == "unresolved":
        add("IDENTITY_ELEMENT_UNRESOLVED", "combat_identity.element", "角色属性尚未确定。", "从正式属性列表中选择属性。")
    if kit.combat_identity.combat_profession not in _KNOWN_PROFESSIONS:
        add("IDENTITY_PROFESSION_UNRESOLVED", "combat_identity.combat_profession", "战斗职业尚未映射到六职业分类。", "核对角色正式职业后选择强袭、破势、触媒、协击、增幅或防护。")
    if kit.combat_identity.team_role in _KNOWN_PROFESSIONS:
        add("IDENTITY_ROLE_COLLAPSED", "combat_identity.team_role", "队伍职责不能复用战斗职业 ID。", "将职业和主 C／副 C／辅助等队伍职责分别填写。")
    if len(kit.constellations) != 6:
        add("CONSTELLATION_COUNT", "constellations", "命座记录未完整覆盖六命。", "补齐 C1–C6；未确认效果应标记为待审核，而不是编造。")
    constellation_by_id = {
        item.get("id"): item
        for item in kit.constellations
        if isinstance(item, Mapping) and isinstance(item.get("id"), str)
    }
    c3 = constellation_by_id.get("C3")
    if isinstance(c3, Mapping):
        c3_modifiers = c3.get("progression_modifiers")
        c3_modifiers = c3_modifiers if isinstance(c3_modifiers, Mapping) else {}
        c3_bonus = c3_modifiers.get("skill_level_bonus")
        r_configured = kit.skills["r"].status == "DEFINED"
        c3_effect, c3_skill_slots = _authoring_c3_rule_values(r_configured)
        c3_effect_complies = _authoring_c3_effect_complies(
            c3.get("effect"), include_r=r_configured
        )
        legacy_rule_can_be_assembled = not c3_modifiers and c3_effect_complies
        expected_c3_modifiers = {
            "skill_level_bonus": CONSTELLATION_3_SKILL_LEVEL_BONUS,
            "skill_slots": c3_skill_slots,
        }
        if not legacy_rule_can_be_assembled and (
            type(c3_bonus) is not int
            or c3_modifiers != expected_c3_modifiers
        ):
            add(
                "C3_FIXED_LEVEL_RULE_MISSING",
                "constellations.C3.progression_modifiers",
                "C3 没有保留程序定义的固定 +3 技能槽位。",
                f"将 C3 结构修复为 skill_level_bonus = 3、skill_slots = {c3_skill_slots}。",
            )
        if not c3_effect_complies:
            add(
                "C3_FIXED_EFFECT_MISMATCH",
                "constellations.C3.effect",
                f"C3 效果必须由程序组装为：{c3_effect}",
                "保留 AI 命名；C3 效果由程序根据 R 是否配置生成。",
            )
    for constellation_id, constellation in constellation_by_id.items():
        if constellation_id == "C3":
            continue
        modifiers = constellation.get("progression_modifiers")
        if isinstance(modifiers, Mapping) and (
            "skill_level_bonus" in modifiers or "skill_slots" in modifiers
        ):
            add(
                "SKILL_LEVEL_RULE_OUTSIDE_C3",
                f"constellations.{constellation_id}.progression_modifiers",
                f"技能等级提升固定属于 C3，{constellation_id} 不能承载该规则。",
                "移除该命座的技能等级修饰；项目没有固定 C5 技能等级提升规则。",
            )

    effect_ids: set[str] = set()
    for slot in REQUIRED_SKILL_SLOTS:
        skill = kit.skills[slot]
        if skill.status != "DEFINED":
            add("REQUIRED_SKILL_UNRESOLVED", f"skills.{slot}", "必备技能尚未形成可审核的设计。", "填写技能名称与最小可执行规则。")
        _check_skill(slot, skill, add, effect_ids)
    if kit.skills["r"].status not in {"DEFINED", "NO_SKILL"}:
        add("OPTIONAL_R_UNRESOLVED", "skills.r", "R 必须明确设计或标记 NO_SKILL。", "完成 R 设计，或选择 NO_SKILL。")
    elif kit.skills["r"].status == "DEFINED":
        _check_skill("r", kit.skills["r"], add, effect_ids)

    for index, resource in enumerate(kit.resources):
        amount = resource.get("amount")
        if isinstance(amount, bool) or (amount is not None and (not isinstance(amount, (int, float)) or amount < 0)):
            add("RESOURCE_AMOUNT_INVALID", f"resources[{index}].amount", "资源收支必须是非负数值。", "分别记录消耗与获取，不使用负数隐藏方向。")
        if resource.get("operation") == "gain" and resource.get("cap") is None:
            add("RESOURCE_CAP_MISSING", f"resources[{index}].cap", "可累积资源未声明上限。", "提供容量上限，或明确写出不可累积。", blocking=False)
    for index, state in enumerate(kit.states):
        if state.get("operation") in {"create", "refresh", "create_or_refresh"} and not (
            isinstance(state.get("duration_seconds"), (int, float))
            or isinstance(state.get("expires_on"), str)
        ):
            add("STATE_EXPIRY_MISSING", f"states[{index}]", "状态缺少明确的失效条件。", "设置持续时间或可观察的结束事件。")

    review_state = "VALIDATED" if not any(item["blocking"] for item in findings) else "REVIEW_REQUIRED"
    if findings and review_state == "VALIDATED":
        review_state = "REVIEW_REQUIRED"
    return {
        "schema_version": "combat-skillkit-evaluation/2.0",
        "structure_status": "STRUCTURE_VALID" if not any(item["blocking"] and not item.get("approval_only") for item in findings) else "INVALID",
        "mechanism_verification": verification,
        "status": "PASS" if not any(item["blocking"] for item in findings) else "REVIEW_REQUIRED",
        "review_state": review_state,
        "human_review_state": "REVIEW_REQUIRED",
        "findings": findings,
        "summary": "检查通过；仍需人工审核。" if not findings else f"发现 {len(findings)} 项需要处理或确认。",
    }


def _check_skill(slot: str, skill: CombatSkillV2, add, effect_ids: set[str]) -> None:
    for index, effect in enumerate(skill.effects):
        path = f"skills.{slot}.effects[{index}]"
        if effect.effect_id in effect_ids:
            add("EFFECT_ID_DUPLICATE", f"{path}.effect_id", "效果 ID 重复。", "为每个独立结算效果分配稳定且唯一的 ID。")
        effect_ids.add(effect.effect_id)
        if not effect.source.owner_actor_id or not effect.source.source_skill_id:
            add("EVENT_SOURCE_INCOMPLETE", f"{path}.source", "效果缺少来源所有者或来源技能。", "明确 actor、owner、target、source action、source skill 与 cause damage 的适用字段。")
        if effect.operation in {"deal_damage", "trigger", "grant_resource"} and effect.details.get("recursive") is True and not effect.once_per_action:
            add("INFINITE_TRIGGER_RISK", path, "效果可能触发自身且没有单次动作去重。", "限定触发链并按 source_action_id 去重。")
        amount = effect.amount
        if amount is not None and amount > 1000:
            add("EXTREME_VALUE_REVIEW", f"{path}.amount", "倍率超过 1000%，需要人工确认数值风险。", "核对单位、成长层级与是否重复叠加。", blocking=False)
    for index, rule in enumerate(skill.resource_rules):
        amount = rule.get("amount")
        if isinstance(amount, bool) or not isinstance(amount, (int, float)) or amount < 0:
            add("RESOURCE_RULE_AMOUNT_INVALID", f"skills.{slot}.resource_rules[{index}].amount", "资源规则金额必须是非负数值。", "明确 gain/cost 操作并填写合法金额。")
    for index, transition in enumerate(skill.state_transitions):
        if transition.get("operation") in {"create", "refresh", "consume_then_refresh"} and not (
            isinstance(transition.get("duration_seconds"), (int, float))
            or isinstance(transition.get("expires_on"), str)
            or transition.get("operation") == "consume_then_refresh"
        ):
            add("SKILL_STATE_EXPIRY_MISSING", f"skills.{slot}.state_transitions[{index}]", "技能状态没有明确生命周期。", "填写持续时间或终止事件。")
    for key, values in skill.level_scaling.items():
        if len(values) != 15:
            add("LEVEL_SCALING_INCOMPLETE", f"skills.{slot}.level_scaling.{key}", "倍率必须覆盖有效技能等级 1–15。", "补齐等级表，三命加级后按 15 级封顶。")


def simulate_combat_skillkits(
    kits: list[CombatSkillKitV2],
    events: list[Any],
    *,
    team_rules: dict[str, Any],
    initial_active_actor_id: Any,
    initial_support_meter: Any,
    constellations: Any,
) -> dict[str, Any]:
    """Execute a deterministic discrete event script; it does not model game physics."""

    original_kits = kits
    kits = [_admission_only_kit(kit) if kit.mechanic_program is not None or kit.execution_backend == "generic" else kit for kit in kits]
    by_character = {kit.character_id: kit for kit in kits}
    if len(by_character) != len(kits):
        raise _request_error("队伍中的 character_id 必须唯一。")
    active = initial_active_actor_id if isinstance(initial_active_actor_id, str) and initial_active_actor_id in by_character else kits[0].character_id
    meter = initial_support_meter if isinstance(initial_support_meter, (int, float)) and not isinstance(initial_support_meter, bool) else 0
    meter_cap = _team_meter_cap(kits, team_rules)
    meter = min(max(float(meter), 0.0), meter_cap)
    level_map = {
        kit.character_id: {
            slot: kit.skills[slot].base_level for slot in ALL_SKILL_SLOTS
        }
        for kit in kits
    }
    configured_levels = team_rules.get("skill_levels")
    if isinstance(configured_levels, dict):
        for actor_id, values in configured_levels.items():
            if actor_id in level_map and isinstance(values, dict):
                level_map[actor_id].update(values)
    constellation_map = constellations if isinstance(constellations, dict) else {}
    resources, resource_caps = _initial_resource_state(kits, team_rules)
    time_ms = 0
    cooldowns: dict[tuple[str, str], int] = {}
    charges: dict[tuple[str, str], int] = {}
    charge_maxima: dict[tuple[str, str], int] = {}
    charge_recovery: dict[tuple[str, str], list[int]] = {}
    states: dict[str, dict[str, Any]] = {}
    actions: dict[str, dict[str, Any]] = {}
    used_effects: set[tuple[str, str]] = set()
    used_resource_awards: set[tuple[str, str, str]] = set()
    used_transitions: set[tuple[str, str, str]] = set()
    used_damage_ids: set[str] = set()
    used_reactions: set[tuple[str, str, str]] = set()
    damage_action_sources: dict[str, str] = {}
    output: list[dict[str, Any]] = []
    blockers = 0
    assumptions: list[str] = []
    has_generic_scenario_inputs = False
    if team_rules.get("support_meter_cost") is None:
        assumptions.append("Support 切换消耗未配置；系统不会猜测正式支援条门槛。")
    rule_version = team_rules.get("reaction_rule_version")
    if not rule_version:
        assumptions.append("未配置版本化反应规则；晶裂事件不会自动触发或获得倍率。")

    for index, event in enumerate(events):
        if not isinstance(event, dict):
            output.append(_event_result(index, None, "REJECTED", "事件必须是对象。"))
            blockers += 1
            continue
        event_time = event.get("at_ms")
        if not isinstance(event_time, int) or isinstance(event_time, bool) or event_time < time_ms:
            output.append(_event_result(index, event, "REJECTED", "事件时间必须是单调递增的非负整数毫秒。"))
            blockers += 1
            continue
        time_ms = event_time
        _restore_charges(time_ms, charges, charge_recovery, charge_maxima)
        expired_states = _expire_states(time_ms, states)
        kind = event.get("kind")
        result: dict[str, Any]
        if kind == "wait":
            result = {"outcome": "ACCEPTED", "reason": "逻辑时间推进；没有虚构动作。"}
        elif kind == "switch":
            incoming = event.get("actor_id")
            if incoming not in by_character:
                result = {"outcome": "REJECTED", "reason": "切换目标不在当前队伍中。"}
            else:
                active = incoming
                result = {"outcome": "ACCEPTED", "reason": "普通切换；不会自动触发 Support。", "active_actor_id": active}
        elif kind == "support_switch":
            incoming = event.get("actor_id")
            meter_cost = team_rules.get("support_meter_cost")
            incoming_kit = by_character.get(incoming)
            support = incoming_kit.skills["support"] if incoming_kit else None
            if incoming_kit is None:
                result = {"outcome": "REJECTED", "reason": "Support 切入目标不在当前队伍中。"}
            elif meter_cost is None:
                result = {"outcome": "NOT_EVALUATED", "reason": "缺少版本化支援条消耗规则，无法判定 Support 合法性。"}
            elif isinstance(meter_cost, bool) or not isinstance(meter_cost, (int, float)) or meter_cost < 0:
                result = {"outcome": "NOT_EVALUATED", "reason": "支援条消耗配置格式错误。"}
            elif support is None or support.status != "DEFINED":
                result = {"outcome": "REJECTED", "reason": "切入角色没有已定义的 Support 技能。"}
            elif meter < float(meter_cost):
                result = {"outcome": "REJECTED", "reason": "支援条不足。", "support_meter": meter}
            else:
                support_slot = support
                support_action_id = event.get("source_action_id") or f"support_{index}_{incoming}"
                damage_id = event.get("cause_damage_id") or f"damage_{index}"
                if support_action_id in actions or damage_id in used_damage_ids:
                    result = {"outcome": "REJECTED", "reason": "Support 动作或伤害来源 ID 重复。"}
                    blockers += 1
                    output.append({"index": index, "at_ms": time_ms, "kind": kind, **result, "support_meter": round(meter, 3)})
                    continue
                support_level = _effective_skill_level(
                    level_map,
                    incoming,
                    "support",
                    constellation_map.get(incoming, 0),
                    r_configured=incoming_kit.skills["r"].status == "DEFINED",
                )
                resource_changes, resource_error = _plan_resource_changes(
                    support_slot.resource_rules,
                    trigger="legal_support_switch",
                    actor_id=incoming,
                    action_id=support_action_id,
                    resources=resources,
                    resource_caps=resource_caps,
                    used_resource_awards=used_resource_awards,
                )
                if resource_error:
                    result = {"outcome": "REJECTED", "reason": resource_error}
                    blockers += 1
                    output.append({"index": index, "at_ms": time_ms, "kind": kind, **result, "support_meter": round(meter, 3)})
                    continue
                meter -= float(meter_cost)
                active = incoming
                source_details = support_slot.source_details
                restore_count = source_details.get("restore_e_charges", 0)
                e_skill = incoming_kit.skills["e"]
                e_key = (incoming, "e")
                if isinstance(restore_count, int) and not isinstance(restore_count, bool) and restore_count > 0 and e_skill.status == "DEFINED":
                    maximum = e_skill.charges or 1
                    charge_maxima[e_key] = maximum
                    charges[e_key] = min(maximum, charges.get(e_key, maximum) + restore_count)
                used_damage_ids.add(damage_id)
                damage_action_sources[damage_id] = support_action_id
                actions[support_action_id] = {"actor_id": incoming, "skill_id": "support", "skill": support_slot, "mode": None, "skill_level": support_level, "target_id": event.get("target_id")}
                damage = []
                triggered_effects = []
                for effect in support_slot.effects:
                    if effect.event == "legal_support_switch" and effect.operation == "deal_damage":
                        amount = _scaled_value(support_slot, effect.details.get("multiplier_key"), support_level)
                        if amount is not None:
                            damage.append({"effect_id": effect.effect_id, "amount_percent_atk": amount, "source_skill_id": effect.source.source_skill_id, "owner_actor_id": incoming, "actor_id": incoming, "source_action_id": support_action_id, "cause_damage_id": damage_id, "target_id": event.get("target_id")})
                    elif effect.event == "legal_support_switch" and effect.operation == "trigger":
                        triggered_effects.append(effect.effect_id)
                _commit_resource_changes(
                    resource_changes, incoming, support_action_id, resources,
                    used_resource_awards,
                )
                incoming_passive = incoming_kit.skills["passive"]
                support_transitions = list(support_slot.state_transitions)
                if incoming_passive.status == "DEFINED":
                    support_transitions.extend(incoming_passive.state_transitions)
                _consumed_states, state_changes = _apply_state_transitions(
                    support_transitions,
                    trigger="legal_support_switch",
                    time_ms=time_ms,
                    actor_id=incoming,
                    target_id=event.get("target_id"),
                    source_action_id=support_action_id,
                    skill_level=support_level,
                    states=states,
                    used_transitions=used_transitions,
                    include_marked_target_transition=False,
                )
                result = {"outcome": "ACCEPTED", "reason": "合法 Support 切换；普通切换不会触发此动作。", "active_actor_id": active, "support_meter": meter, "support_action_id": support_action_id, "effective_skill_level": support_level, "damage": damage, "triggered_effects": triggered_effects, "resource_changes": resource_changes, "e_charges_remaining": charges.get(e_key, e_skill.charges or 1)}
                result["state_changes"] = state_changes
                support_action = {"actor_id": incoming, "skill_id": "support", "skill": support_slot, "mode": None, "skill_level": support_level, "target_id": event.get("target_id")}
                if damage:
                    # A legal Support switch can itself be the next actor's direct hit.
                    _apply_afterglow(
                        incoming, support_action_id, damage_id, event.get("target_id"),
                        support_slot, by_character, states, damage, time_ms=time_ms,
                    )
                result["axis_event"] = _apply_axis_beats(event, support_action, incoming_kit, by_character, states, constellation_map, level_map, damage, time_ms=time_ms)
        elif kind == "use_skill":
            actor_id, slot = event.get("actor_id", active), event.get("skill_id")
            kit = by_character.get(actor_id)
            if kit is None or slot not in ALL_SKILL_SLOTS:
                result = {"outcome": "REJECTED", "reason": "角色或技能槽无效。"}
            elif actor_id != active:
                result = {"outcome": "REJECTED", "reason": "后台角色不能冒充前台主动释放技能。"}
            elif kit.skills[slot].status != "DEFINED":
                result = {"outcome": "REJECTED", "reason": "技能没有配置为可执行动作。"}
            else:
                skill = kit.skills[slot]
                mode = event.get("mode")
                if skill.modes and mode not in skill.modes:
                    result = {"outcome": "REJECTED", "reason": "该技能必须选择一个合法模式。", "available_modes": list(skill.modes)}
                else:
                    key = (actor_id, slot)
                    constellation_level = constellation_map.get(actor_id, 0)
                    skill_level = _effective_skill_level(
                        level_map,
                        actor_id,
                        slot,
                        constellation_level,
                        r_configured=kit.skills["r"].status == "DEFINED",
                    )
                    mode_details = _effective_mode_details(
                        kit, slot, skill, mode, constellation_level
                    )
                    charge_max = skill.charges or 1
                    charge_maxima[key] = charge_max
                    charges.setdefault(key, charge_max)
                    cooldown_until = cooldowns.get(key, -1)
                    if time_ms < cooldown_until:
                        result = {"outcome": "REJECTED", "reason": "技能仍在冷却。", "available_at_ms": cooldown_until}
                    elif charges[key] <= 0:
                        result = {"outcome": "REJECTED", "reason": "技能充能尚未恢复。"}
                    else:
                        action_id = event.get("source_action_id") or f"action_{index}_{actor_id}_{slot}"
                        if action_id in actions:
                            result = {"outcome": "REJECTED", "reason": "source_action_id 重复。"}
                            blockers += 1
                        else:
                            resource_rules = list(skill.resource_rules)
                            if mode in skill.modes:
                                resource_rules.extend(skill.modes[mode].resource_rules)
                            resource_changes, resource_error = _plan_resource_changes(
                                resource_rules,
                                trigger="on_use",
                                actor_id=actor_id,
                                action_id=action_id,
                                resources=resources,
                                resource_caps=resource_caps,
                                used_resource_awards=used_resource_awards,
                            )
                            if resource_error:
                                result = {"outcome": "REJECTED", "reason": resource_error}
                                blockers += 1
                            else:
                                _commit_resource_changes(
                                    resource_changes, actor_id, action_id, resources,
                                    used_resource_awards,
                                )
                                if skill.charges:
                                    charges[key] -= 1
                                    recovery_ms = int((skill.cooldown_seconds or 0) * 1000)
                                    pending = charge_recovery.setdefault(key, [])
                                    recovery_start = max(time_ms, max(pending) if pending else time_ms)
                                    pending.append(recovery_start + recovery_ms)
                                elif skill.cooldown_seconds:
                                    cooldowns[key] = time_ms + int(skill.cooldown_seconds * 1000)
                                actions[action_id] = {"actor_id": actor_id, "skill_id": slot, "skill": skill, "mode": mode, "mode_details": mode_details, "skill_level": skill_level, "target_id": event.get("target_id")}
                                transitions = list(skill.state_transitions)
                                if mode in skill.modes:
                                    transitions.extend(skill.modes[mode].state_transitions)
                                _consumed_states, state_changes = _apply_state_transitions(
                                    transitions,
                                    trigger="on_use",
                                    time_ms=time_ms,
                                    actor_id=actor_id,
                                    target_id=event.get("target_id"),
                                    source_action_id=action_id,
                                    skill_level=skill_level,
                                    states=states,
                                    used_transitions=used_transitions,
                                    include_marked_target_transition=False,
                                )
                                axis_created = _start_axis_from_skill(
                                    skill, mode, actor_id, event.get("target_id"), action_id,
                                    time_ms, states, mode_details=mode_details,
                                    skill_level=skill_level,
                                )
                                result = {"outcome": "ACCEPTED", "reason": "技能已按离散规则释放；命中仍需独立事件。", "source_action_id": action_id, "effective_skill_level": skill_level, "action_time_seconds": mode_details.get("action_time_seconds"), "charges_remaining": charges.get(key, charge_max), "resource_changes": resource_changes, "state_changes": state_changes}
                                if axis_created:
                                    result["axis_state"] = copy.deepcopy(states.get("axis"))

        elif kind == "direct_hit":
            result, meter = _resolve_direct_hit(
                event, index, active, by_character, actions, states,
                used_effects, used_resource_awards, used_transitions, used_damage_ids, meter, meter_cap,
                level_map, constellation_map, resources, resource_caps,
            )
            if result.get("outcome") == "ACCEPTED":
                damage_action_sources[result["cause_damage_id"]] = result["source_action_id"]
            if result.get("outcome") == "REJECTED":
                blockers += 1
        elif kind == "reaction":
            source = event.get("rule_source_id")
            allowed_rules = team_rules.get("allowed_reaction_rule_ids", [])
            source_action = actions.get(event.get("source_action_id"))
            reaction_key = (
                str(event.get("source_action_id") or ""),
                str(event.get("cause_damage_id") or ""),
                str(source or ""),
            )
            if (
                not rule_version
                or not isinstance(source, str)
                or not isinstance(allowed_rules, list)
                or source not in allowed_rules
                or source_action is None
                or damage_action_sources.get(event.get("cause_damage_id")) != event.get("source_action_id")
                or event.get("actor_id") != source_action.get("actor_id")
                or event.get("cause_damage_id") not in used_damage_ids
                or not isinstance(event.get("target_id"), str)
            ):
                result = {"outcome": "NOT_EVALUATED", "reason": "反应规则没有有效的版本化来源，未确认触发。"}
            elif reaction_key in used_reactions:
                result = {"outcome": "REJECTED", "reason": "同一来源动作的反应事件不能重复结算。"}
                blockers += 1
            else:
                used_reactions.add(reaction_key)
                result = {"outcome": "EXPERIMENTAL", "reason": "按显式实验规则和前置动作记录；不代表正式 Canon。", "rule_version": rule_version, "rule_source_id": source, "reaction_id": event.get("reaction_id"), "source_action_id": event.get("source_action_id"), "cause_damage_id": event.get("cause_damage_id"), "target_id": event.get("target_id")}
                axis = states.get("axis")
                if axis and axis.get("target_id") == event.get("target_id") and axis.get("legal_reaction") is None:
                    axis["legal_reaction"] = {
                        "reaction_id": event.get("reaction_id"),
                        "rule_version": rule_version,
                        "rule_source_id": source,
                    }
                    owner_kit = by_character.get(axis.get("owner_actor_id"))
                    if owner_kit is not None:
                        bonus = _axis_bonus_record(
                            owner_kit,
                            "crystallize_harmony",
                            axis.get("q_skill_level", 1),
                            phase="CRYSTALLIZE_HARMONY",
                            actor_id=event.get("actor_id"),
                            source_action_id=axis.get("source_action_id"),
                            trigger_action_id=event.get("source_action_id"),
                            cause_damage_id=event.get("cause_damage_id"),
                            target_id=event.get("target_id"),
                        )
                        if bonus is not None:
                            result["damage_bonus"] = [bonus]
                            axis["crystallize_bonus_awarded"] = True
        elif kind == "target_invalidated":
            target_id = event.get("target_id")
            axis = states.get("axis")
            owner_id = event.get("actor_id")
            if owner_id not in by_character and isinstance(axis, dict) and axis.get("target_id") == target_id:
                owner_id = axis.get("owner_actor_id")
            state_changes: list[dict[str, Any]] = []
            owner_kit = by_character.get(owner_id)
            if owner_kit is not None and isinstance(target_id, str):
                transitions = [
                    transition
                    for skill in owner_kit.skills.values()
                    for transition in [
                        *skill.state_transitions,
                        *(item for mode in skill.modes.values() for item in mode.state_transitions),
                    ]
                    if transition.get("event") == "target_invalidated"
                ]
                _consumed_states, state_changes = _apply_state_transitions(
                    transitions,
                    trigger="target_invalidated",
                    time_ms=time_ms,
                    actor_id=owner_id,
                    target_id=target_id,
                    source_action_id=event.get("event_id") or f"target_invalidated_{index}",
                    skill_level=None,
                    states=states,
                    used_transitions=used_transitions,
                    include_marked_target_transition=False,
                )
            result = _invalidate_target(event, kits, states, constellation_map)
            result["state_changes"] = state_changes
        elif kind == "mechanic_event":
            mechanic_event_type = event.get("mechanic_event_type")
            if mechanic_event_type in _SCENARIO_MECHANIC_EVENT_TYPES:
                has_generic_scenario_inputs = True
                result = {
                    "outcome": "SCENARIO_INPUT",
                    "mechanic_event_type": mechanic_event_type,
                    "reason": "仅作为通用机制的情景输入；不构成正式战斗事实或公共反应证据。",
                }
            else:
                result = {
                    "outcome": "REJECTED",
                    "reason": "mechanic_event 只接受 resource_changed、state_changed 或 object_invalidated 情景事件。",
                }
                blockers += 1
        else:
            result = {"outcome": "REJECTED", "reason": "不支持的事件类型；没有创建隐式事件。"}
            blockers += 1
        event_result = {"index": index, "at_ms": time_ms, "kind": kind, **result, "support_meter": round(meter, 3)}
        if expired_states:
            event_result["expired_states"] = expired_states
            if any(item["state_id"] == "axis" for item in expired_states) and not event_result.get("axis_event"):
                event_result["axis_event"] = next(
                    item["reason"] for item in expired_states if item["state_id"] == "axis"
                )
        output.append(event_result)

    simulation = {
        "schema_version": "combat-skillkit-simulation/2.0",
        "status": (
            "COMPLETED_WITH_REJECTIONS" if blockers
            else "COMPLETED_WITH_SCENARIO_INPUTS" if has_generic_scenario_inputs
            else "COMPLETED"
        ),
        "model_scope": "DISCRETE_RULE_EVENTS_ONLY",
        "active_actor_id": active,
        "support_meter": {"value": round(meter, 3), "cap": meter_cap},
        "resources": resources,
        "events": output,
        "states": states,
        "assumptions": list(dict.fromkeys(assumptions)),
        "reaction_rule_version": rule_version,
    }
    generic_programs = [kit for kit in original_kits if kit.mechanic_program is not None]
    if generic_programs:
        event_results_by_index = {
            item.get("index"): item
            for item in output
            if isinstance(item, dict) and isinstance(item.get("index"), int)
        }
        generic_events = _generic_events_from_simulation(events, event_results_by_index, actions)
        _attach_generic_resource_deltas(generic_events, original_kits)
        if len(generic_events) > 300:
            simulation["generic_mechanic"] = {
                "status": "NOT_EXECUTED_LIMIT",
                "reason_code": "MECHANIC_EXTERNAL_EVENT_LIMIT",
                "event_count": len(generic_events),
                "limit": 300,
            }
        else:
            actor_identities = {
                kit.character_id: kit.combat_identity.model_dump(mode="json")
                for kit in kits
            }
            traces: dict[str, Any] = {}
            for kit in generic_programs:
                try:
                    raw_constellation_level = constellation_map.get(kit.character_id, 0)
                    constellation_level = (
                        raw_constellation_level
                        if isinstance(raw_constellation_level, int)
                        and not isinstance(raw_constellation_level, bool)
                        and 0 <= raw_constellation_level <= 6
                        else 0
                    )
                    skill_levels = {
                        slot: _effective_skill_level(
                            level_map,
                            kit.character_id,
                            slot,
                            constellation_level,
                            r_configured=kit.skills["r"].status == "DEFINED",
                        )
                        for slot in ALL_SKILL_SLOTS
                    }
                    program_events = [
                        event.model_copy(update={"skill_levels": skill_levels})
                        for event in generic_events
                    ]
                    trace = interpret_mechanic_program(
                        kit.mechanic_program,
                        program_events,
                        initial_resources=team_rules.get("resource_values", {}).get(kit.character_id, {}),
                        initial_resources_by_actor=team_rules.get("resource_values", {}),
                        actor_identities=actor_identities,
                        constellation_levels={
                            actor_id: int(level)
                            for actor_id, level in constellation_map.items()
                            if isinstance(level, int) and not isinstance(level, bool)
                        },
                        active_constellation_level=constellation_level,
                    )
                    initial_actor_ledgers = team_rules.get("resource_values", {})
                    for actor_id, ledger in trace.get("resources_by_actor", {}).items():
                        if actor_id == kit.character_id:
                            continue
                        initial_ledger = initial_actor_ledgers.get(actor_id, {})
                        if any(value != initial_ledger.get(key, 0) for key, value in ledger.items()):
                            # This program can observe companion resources, but it cannot
                            # settle a second actor's legacy/program ledger authoritatively.
                            trace.setdefault("capability_gaps", []).append({
                                "gap_id": "CROSS_ACTOR_RESOURCE_SETTLEMENT_UNAVAILABLE",
                                "field_path": "mechanic_program.resources",
                                "missing_capability": "shared_cross_actor_resource_ledger",
                                "evidence": {"actor_id": actor_id},
                            })
                            trace["status"] = "EXECUTABLE_WITH_GAPS"
                    execution_summary = kit.validation_metadata.get("mechanism_execution")
                    summary_gaps = (
                        execution_summary.get("capability_gaps", [])
                        if isinstance(execution_summary, Mapping)
                        else []
                    )
                    if isinstance(summary_gaps, list) and summary_gaps:
                        gap_by_id = {
                            item.get("gap_id"): item
                            for item in trace.get("capability_gaps", [])
                            if isinstance(item, Mapping)
                        }
                        gap_by_id.update({
                            item.get("gap_id"): item
                            for item in summary_gaps
                            if isinstance(item, Mapping) and isinstance(item.get("gap_id"), str)
                        })
                        trace["capability_gaps"] = list(gap_by_id.values())
                        if trace.get("status") != "NOT_RUN":
                            trace["status"] = "EXECUTABLE_WITH_GAPS"
                    if len([item for item in original_kits if item.mechanic_program is not None]) > 1:
                        # Each program currently owns a separate replay. Cross-program state
                        # exchange requires a shared runtime, so it cannot be certified here.
                        trace.setdefault("capability_gaps", []).append({
                            "gap_id": "MULTI_PROGRAM_SHARED_RUNTIME_UNAVAILABLE",
                            "field_path": "mechanic_program",
                            "missing_capability": "shared_cross_program_state_and_resource_ledger",
                        })
                        trace["status"] = "EXECUTABLE_WITH_GAPS"
                    # Admission and settlement are separate. A generic rejection must
                    # remain visible on the corresponding Web event, not just in JSON.
                    for generic_event in trace.get("events", []):
                        if generic_event.get("status") == "REJECTED":
                            origin = generic_event.get("source", {}).get("cause_event_id", "")
                            if origin.startswith("sim:") and origin[4:].isdigit():
                                admitted = event_results_by_index.get(int(origin[4:]))
                                if admitted is not None:
                                    admitted["outcome"] = "REJECTED"
                                    admitted["reason_code"] = generic_event.get("reason_code", "MECHANIC_SETTLEMENT_REJECTED")
                    if trace.get("execution_evidence", {}).get("rejected_operations", 0):
                        simulation["status"] = "COMPLETED_WITH_REJECTIONS"
                    traces[kit.character_id] = trace
                    simulation["resources"][kit.character_id] = trace.get("resources", {})
                except MechanicProgramExecutionError as error:
                    traces[kit.character_id] = {
                        "schema_version": "generic_mechanic_trace/1.0",
                        "status": "NOT_EXECUTED",
                        "reason_code": str(error),
                    }
            simulation["generic_mechanic"] = {
                "status": (
                    "COMPLETED"
                    if all(item.get("status") == "EXECUTED" for item in traces.values())
                    else "COMPLETED_WITH_GAPS"
                ),
                "traces_by_actor": traces,
            }
    scenario = {
        "events": copy.deepcopy(events), "team_rules": copy.deepcopy(team_rules),
        "initial_active_actor_id": initial_active_actor_id, "initial_support_meter": initial_support_meter,
        "constellations": copy.deepcopy(constellation_map),
        "expected_behaviors": team_rules.get("expected_behaviors", []),
    }
    if not isinstance(scenario["expected_behaviors"], list) or len(scenario["expected_behaviors"]) > 64:
        raise _request_error("预期行为必须为最多 64 项的结构化列表。")
    try:
        for expectation in scenario["expected_behaviors"]:
            MechanicExpectationV1.model_validate(expectation)
    except ValidationError:
        raise _request_error("预期行为包含无效字段、类型或检查规则。") from None
    simulation["mechanism_evidence_by_actor"] = {
        kit.character_id: scenario_evidence(kit, {**scenario, "companions": [other.model_dump(mode="json") for other in original_kits if other.character_id != kit.character_id]})
        for kit in original_kits if kit.mechanic_program is not None
    }
    return simulation


def _replay_mechanism_scenario(kit, scenario):
    events = scenario.get("events", [])
    companions = scenario.get("companions", [])
    if not isinstance(events, list) or len(events) > 300 or not isinstance(companions, list) or len(companions) > 3:
        raise ValueError("scenario limits exceeded")
    result = simulate_combat_skillkits(
        [kit, *[CombatSkillKitV2.model_validate(item) for item in companions]], events,
        team_rules=scenario.get("team_rules", {}),
        initial_active_actor_id=scenario.get("initial_active_actor_id"),
        initial_support_meter=scenario.get("initial_support_meter", 0),
        constellations=scenario.get("constellations", {}),
    )
    trace = result.get("generic_mechanic", {}).get("traces_by_actor", {}).get(kit.character_id, {})
    if any(event.get("outcome") in {"REJECTED", "NOT_EVALUATED"} for event in result["events"]):
        return {**trace, "status": "EXECUTION_FAILED"}
    return trace


def _admission_only_kit(kit):
    """Keep action eligibility/cooldowns; generic programs own all settlement."""
    payload = kit.model_dump(mode="json")
    for skill in payload["skills"].values():
        for group in [skill, *skill.get("modes", {}).values()]:
            for key in ("effects", "resource_rules", "state_transitions"):
                group[key] = []
            group["source_details"] = {}
        skill["level_scaling"] = {}
    payload["states"] = []
    return CombatSkillKitV2.model_validate(payload)


def _attach_generic_resource_deltas(events, kits):
    """Adapt declared slot resource actions once into the authoritative generic ledger."""
    by_id = {kit.character_id: kit for kit in kits if kit.mechanic_program is not None}
    consumed = set()
    for event in events:
        kit = by_id.get(event.source.actor_id)
        if kit is None or event.source.skill_slot not in kit.skills:
            continue
        trigger = {"skill_used": "on_use", "direct_hit": "direct_hit", "support_switch": "legal_support_switch"}.get(event.event_type)
        skill = kit.skills[event.source.skill_slot]
        rules = [*skill.resource_rules]
        if event.source.skill_mode_id in skill.modes:
            rules.extend(skill.modes[event.source.skill_mode_id].resource_rules)
        deltas = {}
        for rule in rules:
            if rule.get("trigger") != trigger or rule.get("operation") not in {"gain", "spend", "cost"}:
                continue
            resource = rule.get("resource_id")
            key = (event.source.actor_id, event.source.source_action_id, resource, rule["operation"])
            if key in consumed:
                continue
            consumed.add(key)
            if resource not in {item.resource_id for item in kit.mechanic_program.resources}:
                raise _request_error("技能资源必须在通用机制资源表中声明，不能使用第二套账本。")
            amount = rule.get("amount")
            if isinstance(amount, bool) or not isinstance(amount, (int, float)) or not math.isfinite(amount) or amount < 0:
                raise _request_error("技能资源变化必须为有限非负数值。")
            conflict = any(op.resource_id == resource and op.operation in {"resource_delta", "resource_set"} for program_rule in kit.mechanic_program.rules if program_rule.event_type == event.event_type for op in program_rule.operations)
            if conflict:
                raise _request_error("同一事件的同一资源存在双重结算声明，请选择唯一资源动作来源。")
            deltas[resource] = deltas.get(resource, 0) + (amount if rule["operation"] == "gain" else -amount)
        event.resource_deltas = {key: Decimal(str(value)) for key, value in deltas.items()}


def _generic_events_from_simulation(events, result_by_index, actions) -> list[MechanicEventV1]:
    """Translate only events accepted by the existing simulator into the IR."""

    generic_events: list[MechanicEventV1] = []
    for index, event in enumerate(events):
        if not isinstance(event, dict):
            continue
        result = result_by_index.get(index)
        if not isinstance(result, dict) or result.get("outcome") not in {"ACCEPTED", "EXPERIMENTAL", "SCENARIO_INPUT"}:
            continue
        kind = event.get("kind")
        source_action_id = result.get("source_action_id") or event.get("source_action_id")
        action = actions.get(source_action_id) if isinstance(source_action_id, str) else None
        actor_id = result.get("actor_id") or (action.get("actor_id") if isinstance(action, dict) else event.get("actor_id"))
        skill_slot = result.get("source_skill_id") or (action.get("skill_id") if isinstance(action, dict) else None)
        if skill_slot is None and kind == "support_switch" and result.get("outcome") == "ACCEPTED":
            # The simulator's legal Support transition is produced by this slot;
            # preserve that identity in the generic event source for state/rule bindings.
            skill_slot = "support"
        mode_id = action.get("mode") if isinstance(action, dict) else event.get("mode")
        target_id = result.get("target_id") or event.get("target_id")
        cause_damage_id = result.get("cause_damage_id") or event.get("cause_damage_id")
        source = {
            "actor_id": actor_id if isinstance(actor_id, str) else None,
            "skill_slot": skill_slot if skill_slot in ALL_SKILL_SLOTS else None,
            "skill_mode_id": mode_id if isinstance(mode_id, str) else None,
            "source_action_id": source_action_id if isinstance(source_action_id, str) else None,
            "target_id": target_id if isinstance(target_id, str) else None,
            "cause_event_id": f"sim:{index}",
            "cause_damage_id": cause_damage_id if isinstance(cause_damage_id, str) else None,
        }
        event_type = event.get("mechanic_event_type") if kind == "mechanic_event" else {
            "use_skill": "skill_used",
            "direct_hit": "direct_hit",
            "support_switch": "support_switch",
            "switch": "actor_switched",
            "reaction": "reaction",
            "wait": "time_advanced",
            "target_invalidated": "target_invalidated",
        }.get(kind)
        if event_type is None:
            continue
        parameters = _validated_mechanic_parameters(event.get("mechanic_parameters"))
        evidence_status = "unverified"
        provenance_status = (
            "scenario_only"
            if result.get("outcome") == "SCENARIO_INPUT"
            else "simulator_accepted"
        )
        if event_type == "reaction" and result.get("outcome") == "EXPERIMENTAL":
            parameters.update({
                "reaction_rule_id": str(result.get("rule_source_id", event.get("rule_source_id", ""))),
                "reaction_rule_version": str(result.get("rule_version", "")),
            })
            evidence_status = "validated"
        base_sequence = index * 2
        base_event = MechanicEventV1(
            event_id=f"sim:{index}:{event_type}",
            event_type=event_type,
            at_ms=int(event.get("at_ms", 0)),
            source=source,
            parameters=parameters,
            replacement_target_id=(
                event.get("replacement_target_id")
                if isinstance(event.get("replacement_target_id"), str)
                else None
            ),
            skill_level=(
                result.get("effective_skill_level")
                if isinstance(result.get("effective_skill_level"), int)
                else None
            ),
            sequence=base_sequence,
            evidence_status=evidence_status,
            provenance_status=provenance_status,
        )
        generic_events.append(base_event)
        damage_records = result.get("damage")
        if event_type in {"direct_hit", "support_switch"} and isinstance(damage_records, list) and damage_records:
            damage_amount = sum(
                float(item.get("amount_percent_atk", 0))
                for item in damage_records
                if isinstance(item, dict)
                and isinstance(item.get("amount_percent_atk"), (int, float))
                and not isinstance(item.get("amount_percent_atk"), bool)
            )
            generic_events.append(MechanicEventV1(
                event_id=f"sim:{index}:damage_settled",
                event_type="damage_settled",
                at_ms=base_event.at_ms,
                source=source,
                parameters={**parameters, "damage_percent_atk": damage_amount},
                skill_level=base_event.skill_level,
                sequence=base_sequence + 1,
                provenance_status=provenance_status,
            ))
    return generic_events


def _validated_mechanic_parameters(value: Any) -> dict[str, str | int | float | bool]:
    """Accept only explicit bounded scalar inputs for generic rule conditions."""

    if not isinstance(value, dict) or len(value) > 24:
        return {}
    output: dict[str, str | int | float | bool] = {}
    for key, item in value.items():
        if not isinstance(key, str) or not re.fullmatch(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,99}$", key):
            continue
        if isinstance(item, str) and len(item) <= 100:
            output[key] = item
        elif isinstance(item, bool):
            output[key] = item
        elif isinstance(item, int) and abs(item) <= 1_000_000:
            output[key] = item
        elif isinstance(item, float) and math.isfinite(item) and abs(item) <= 1_000_000:
            output[key] = item
    return output


def _resolve_direct_hit(
    event, index, active, by_character, actions, states, used_effects,
    used_resource_awards, used_transitions, used_damage_ids, meter, meter_cap,
    level_map, constellation_map, resources, resource_caps,
):
    action_id = event.get("source_action_id")
    action = actions.get(action_id)
    if action is None:
        return {"outcome": "REJECTED", "reason": "direct_hit 必须引用本次脚本中已创建的 source_action_id。"}, meter
    actor_id = event.get("actor_id")
    if actor_id is not None and actor_id != action["actor_id"]:
        return {"outcome": "REJECTED", "reason": "命中 actor_id 与来源动作不一致。"}, meter
    actor_id = action["actor_id"]
    kit = by_character[actor_id]
    if actor_id != active:
        return {"outcome": "REJECTED", "reason": "后台角色不能产生未授权的前台直接命中。"}, meter
    if event.get("legal") is not True:
        return {"outcome": "REJECTED", "reason": "命中事件必须明确标记为合法动作命中。"}, meter
    damage_id = event.get("cause_damage_id") or f"damage_{index}"
    if damage_id in used_damage_ids:
        return {"outcome": "REJECTED", "reason": "cause_damage_id 重复，拒绝重复结算。"}, meter
    skill = action["skill"]
    resource_rules = list(skill.resource_rules)
    mode_name = action.get("mode")
    if mode_name in skill.modes:
        resource_rules.extend(skill.modes[mode_name].resource_rules)
    resource_changes, resource_error = _plan_resource_changes(
        resource_rules,
        trigger="direct_hit",
        actor_id=actor_id,
        action_id=action_id,
        resources=resources,
        resource_caps=resource_caps,
        used_resource_awards=used_resource_awards,
    )
    if resource_error:
        return {"outcome": "REJECTED", "reason": resource_error}, meter
    used_damage_ids.add(damage_id)
    target_id = event.get("target_id", action.get("target_id"))
    multiplier = _skill_direct_multiplier(skill, action["skill_id"], action["skill_level"])
    damage: list[dict[str, Any]] = []
    for effect in skill.effects:
        if effect.event != "direct_hit" or effect.operation != "deal_damage":
            continue
        dedupe_key = (action_id, effect.effect_id)
        if effect.once_per_action and dedupe_key in used_effects:
            continue
        used_effects.add(dedupe_key)
        key = effect.details.get("multiplier_key")
        amount = _scaled_value(skill, key, action["skill_level"]) if isinstance(key, str) else effect.amount
        if amount is not None:
            damage.append({"effect_id": effect.effect_id, "amount_percent_atk": amount, "source_skill_id": effect.source.source_skill_id, "source_action_id": action_id, "cause_damage_id": damage_id, "target_id": target_id})
    if multiplier is not None and not damage:
        damage.append({"effect_id": f"{action['skill_id']}-direct", "amount_percent_atk": multiplier, "source_skill_id": action["skill_id"], "source_action_id": action_id, "cause_damage_id": damage_id, "target_id": target_id})
    meter_before = meter
    meter_gained = 0.0
    for rule in skill.resource_rules:
        if rule.get("resource_id") != "support_meter" or rule.get("operation") != "gain":
            continue
        amount = rule.get("amount")
        award_key = (action_id, str(rule.get("resource_id")), str(rule.get("operation")))
        if isinstance(amount, (int, float)) and not isinstance(amount, bool) and award_key not in used_resource_awards:
            meter_gained += float(amount)
            used_resource_awards.add(award_key)
    transitions = list(skill.state_transitions)
    if mode_name in skill.modes:
        transitions.extend(skill.modes[mode_name].state_transitions)
    consumed_states, state_changes = _apply_state_transitions(
        transitions,
        trigger="direct_hit",
        time_ms=event.get("at_ms", 0),
        actor_id=actor_id,
        target_id=target_id,
        source_action_id=action_id,
        skill_level=action["skill_level"],
        states=states,
        used_transitions=used_transitions,
        include_marked_target_transition=False,
    )
    _apply_state_consumption_effects(
        skill, consumed_states, action, damage_id, target_id, damage, level_map
    )
    _apply_afterglow(
        actor_id, action_id, damage_id, target_id, skill,
        by_character, states, damage, time_ms=event.get("at_ms", 0),
    )
    for rule in skill.resource_rules:
        if rule.get("operation") != "gain_if_state_consumed" or rule.get("state_id") not in consumed_states:
            continue
        resource_key = (action_id, str(rule.get("resource_id")), str(rule.get("operation")))
        amount = rule.get("amount")
        if resource_key not in used_resource_awards and isinstance(amount, (int, float)) and not isinstance(amount, bool):
            meter_gained += float(amount)
            used_resource_awards.add(resource_key)
    meter = min(meter_cap, meter + meter_gained)
    _commit_resource_changes(
        resource_changes, actor_id, action_id, resources, used_resource_awards
    )
    axis_event = _apply_axis_beats(
        event, action, kit, by_character, states, constellation_map, level_map,
        damage, time_ms=event.get("at_ms", 0),
    )
    return {
        "outcome": "ACCEPTED",
        "reason": "命中按真实前置动作和 source 身份结算。",
        "actor_id": actor_id,
        "source_skill_id": action["skill_id"],
        "source_action_id": action_id,
        "cause_damage_id": damage_id,
        "target_id": target_id,
        "damage": damage,
        "axis_state": copy.deepcopy(states.get("axis")),
        "axis_event": axis_event,
        "resource_gain": {"support_meter": meter - meter_before},
        "resource_changes": resource_changes,
        "state_changes": state_changes,
        "effective_skill_level": action["skill_level"],
    }, meter


def _apply_transition(
    transition, *, time_ms, actor_id, target_id, states,
    skill_level=None, source_action_id=None,
):
    state_id = transition.get("state_id")
    if not isinstance(state_id, str):
        return
    operation = transition.get("operation")
    consumed = False
    if operation == "clear":
        existed = state_id in states
        states.pop(state_id, None)
        return existed
    if operation == "consume_then_refresh" and state_id in states:
        states.pop(state_id, None)
        consumed = True
    if operation in {"consume_on_direct_hit"}:
        if state_id in states:
            states.pop(state_id, None)
            consumed = True
        return consumed
    duration = transition.get("duration_seconds")
    expires_at = time_ms + int(duration * 1000) if isinstance(duration, (int, float)) else None
    if operation in {
        "create", "consume_then_refresh", "create_after_direct_hit",
        "create_after_legal_hit",
    }:
        states[state_id] = {
            "state_id": state_id,
            "owner_actor_id": actor_id,
            "target_id": target_id,
            "created_at_ms": time_ms,
            "expires_at_ms": expires_at,
            "remaining_consumptions": transition.get("maximum_consumptions"),
            "skill_level": skill_level,
            "source_action_id": source_action_id,
        }
    return consumed


def _apply_state_transitions(
    transitions,
    *,
    trigger,
    time_ms,
    actor_id,
    target_id,
    source_action_id,
    skill_level,
    states,
    used_transitions,
    include_marked_target_transition,
):
    consumed_states: set[str] = set()
    changes: list[dict[str, Any]] = []
    for transition in transitions:
        if transition.get("event") != trigger:
            continue
        if (
            not include_marked_target_transition
            and transition.get("operation") == "create_if_marked_target_exists"
        ):
            continue
        state_id = transition.get("state_id")
        operation = transition.get("operation")
        key = (source_action_id, str(state_id), str(operation))
        if key in used_transitions:
            continue
        existed_before = state_id in states if isinstance(state_id, str) else False
        consumed = _apply_transition(
            transition,
            time_ms=time_ms,
            actor_id=actor_id,
            target_id=target_id,
            states=states,
            skill_level=skill_level,
            source_action_id=source_action_id,
        )
        if (
            consumed
            and operation in {"consume_on_direct_hit", "consume_then_refresh"}
            and isinstance(state_id, str)
        ):
            consumed_states.add(state_id)
        used_transitions.add(key)
        changes.append({
            "state_id": state_id,
            "operation": operation,
            "changed": (state_id in states) != existed_before or consumed,
        })
    return consumed_states, changes


def _apply_state_consumption_effects(skill, consumed_states, action, damage_id, target_id, damage, level_map):
    if not consumed_states:
        return
    for effect in skill.effects:
        if effect.event != "state_consumed" or effect.operation != "deal_damage":
            continue
        state_id = effect.details.get("state_id")
        if not isinstance(state_id, str) or state_id not in consumed_states:
            continue
        multiplier_key = effect.details.get("multiplier_key")
        amount = _scaled_value(skill, multiplier_key, action["skill_level"])
        if amount is None:
            continue
        damage.append({
            "effect_id": effect.effect_id,
            "amount_percent_atk": amount,
            "owner_actor_id": effect.source.owner_actor_id,
            "actor_id": action["actor_id"],
            "source_skill_id": effect.source.source_skill_id,
            "source_action_id": action.get("source_action_id"),
            "cause_damage_id": damage_id,
            "target_id": target_id,
            "derived": True,
        })


def _apply_afterglow(actor_id, action_id, damage_id, target_id, skill, by_character, states, damage, *, time_ms):
    afterglow = states.get("afterglow")
    if not afterglow or afterglow.get("owner_actor_id") == actor_id:
        return
    if afterglow.get("remaining_consumptions") == 0:
        states.pop("afterglow", None)
        return
    owner_id = afterglow.get("owner_actor_id")
    owner_kit = by_character.get(owner_id)
    if owner_kit is None:
        return
    owner_q = owner_kit.skills["q"]
    for effect in owner_q.effects:
        if effect.event != "next_actor_legal_direct_hit" or effect.operation != "deal_damage":
            continue
        key = effect.details.get("multiplier_key")
        amount = _scaled_value(owner_q, key, afterglow.get("skill_level") or 1)
        if amount is None:
            continue
        damage.append({
            "effect_id": effect.effect_id,
            "amount_percent_atk": amount,
            "owner_actor_id": owner_id,
            "actor_id": actor_id,
            "source_skill_id": effect.source.source_skill_id,
            "source_action_id": afterglow.get("source_action_id"),
            "cause_damage_id": damage_id,
            "target_id": target_id,
            "derived": True,
            "recursive_followup": False,
        })
        states.pop("afterglow", None)
        return


def _effective_mode_details(kit, slot, skill, mode, constellation_level):
    """Resolve a mode's source values and only its declared draft modifiers."""

    mode_record = skill.modes.get(mode) if isinstance(mode, str) else None
    if mode_record is None:
        return {}
    details = copy.deepcopy(mode_record.source_details)
    if slot != "q":
        return details
    level = (
        constellation_level
        if isinstance(constellation_level, int) and not isinstance(constellation_level, bool)
        else 0
    )
    second_beat_gap_bonus = 0.0
    for constellation_index in range(1, min(level, 6) + 1):
        constellation_id = f"C{constellation_index}"
        constellation = next(
            (item for item in kit.constellations if item.get("id") == constellation_id),
            None,
        )
        if not isinstance(constellation, dict):
            continue
        modifiers = constellation.get("combat_modifiers")
        q_modifiers = modifiers.get("q") if isinstance(modifiers, dict) else None
        mode_map = q_modifiers.get("modes") if isinstance(q_modifiers, dict) else None
        override = mode_map.get(mode) if isinstance(mode_map, dict) else None
        if not isinstance(override, dict):
            continue
        for field_name, value in override.items():
            if field_name == "second_beat_gap_bonus_seconds":
                second_beat_gap_bonus += float(value)
            else:
                details[field_name] = value
    if second_beat_gap_bonus:
        base_gap = details.get("maximum_gap_after_first_beat_seconds", 0)
        details["maximum_gap_after_first_beat_seconds"] = float(base_gap) + second_beat_gap_bonus
    return details


def _start_axis_from_skill(
    skill,
    mode,
    actor_id,
    target_id,
    source_action_id,
    time_ms,
    states,
    *,
    mode_details,
    skill_level,
):
    transitions = list(skill.state_transitions)
    selected_mode = skill.modes.get(mode) if isinstance(mode, str) else None
    if selected_mode is not None:
        transitions.extend(selected_mode.state_transitions)
    for transition in transitions:
        if transition.get("operation") != "create_if_marked_target_exists":
            continue
        mark = states.get(transition.get("state_id"))
        mark_state_id = transition.get("state_id")
        if not mark or mark.get("target_id") != target_id:
            # Legacy SkillKit v2 records distinguish the Q axis state from the
            # E target marker; current Creative IR may use one shared ID.
            mark = states.get("marked_target")
            mark_state_id = "marked_target"
        if not mark or mark.get("target_id") != target_id:
            continue
        selected_mode_details = mode_details or transition.get("modes", {}).get(mode)
        if not isinstance(selected_mode_details, dict):
            return False
        duration = selected_mode_details.get("axis_duration_seconds")
        if isinstance(duration, bool) or not isinstance(duration, (int, float)) or duration <= 0:
            return False
        first_beat_window = selected_mode_details.get("first_beat_window_seconds", duration)
        maximum_gap = selected_mode_details.get("maximum_gap_after_first_beat_seconds", 0)
        if (
            isinstance(first_beat_window, bool)
            or not isinstance(first_beat_window, (int, float))
            or isinstance(maximum_gap, bool)
            or not isinstance(maximum_gap, (int, float))
        ):
            return False
        states["axis"] = {
            "state_id": "axis",
            "owner_actor_id": actor_id,
            "target_id": target_id,
            "source_action_id": source_action_id,
            "mode": mode,
            "created_at_ms": time_ms,
            "expires_at_ms": time_ms + int(float(duration) * 1000),
            "first_beat_deadline_ms": time_ms + int(float(first_beat_window) * 1000),
            "maximum_gap_seconds": float(maximum_gap),
            "mode_details": copy.deepcopy(selected_mode_details),
            "q_skill_level": skill_level,
            "first_beat": None,
            "second_beat": None,
            "legal_reaction": None,
            "crystallize_bonus_awarded": False,
            "reassigned": False,
            "status": "ACTIVE",
            "first_beat_requirement": transition.get("first_beat"),
            "second_beat_requirement": transition.get("second_beat"),
        }
        states.pop(mark_state_id, None)
        return True
    return False


def _axis_bonus_record(
    owner_kit,
    multiplier_key,
    skill_level,
    *,
    phase,
    actor_id,
    source_action_id,
    trigger_action_id,
    cause_damage_id,
    target_id,
):
    owner_q = owner_kit.skills["q"]
    amount = _scaled_value(owner_q, multiplier_key, skill_level)
    if amount is None:
        return None
    return {
        "effect_id": f"axis-{phase.lower()}-{multiplier_key}",
        "phase": phase,
        "bonus_key": multiplier_key,
        "damage_bonus_percent": amount,
        "settlement_pool": "existing_damage_bonus",
        "owner_actor_id": owner_kit.character_id,
        "actor_id": actor_id,
        "source_skill_id": "q",
        "source_action_id": source_action_id,
        "trigger_action_id": trigger_action_id,
        "cause_damage_id": cause_damage_id,
        "target_id": target_id,
    }


def _apply_axis_beats(event, action, kit, by_character, states, constellation_map, level_map, damage, *, time_ms):
    axis = states.get("axis")
    if not axis or time_ms > axis.get("expires_at_ms", time_ms):
        return None
    actor_id, target_id = action["actor_id"], event.get("target_id", action.get("target_id"))
    if actor_id == axis["owner_actor_id"] or target_id != axis.get("target_id"):
        return None
    actor_kit = by_character.get(actor_id)
    if actor_kit is None:
        return None
    slot = action["skill_id"]
    if not axis.get("first_beat") and actor_kit.combat_identity.element == "kinetic" and slot in {"basic_attack", "e", "q"}:
        axis["first_beat"] = {"actor_id": actor_id, "source_action_id": event.get("source_action_id"), "at_ms": time_ms}
        axis["second_beat_deadline_ms"] = min(
            axis["expires_at_ms"],
            time_ms + int(axis.get("maximum_gap_seconds", 0) * 1000),
        )
        owner_kit = by_character.get(axis.get("owner_actor_id"))
        mode_details = axis.get("mode_details", {})
        bonus_key = mode_details.get("first_beat_damage_bonus_key") if isinstance(mode_details, dict) else None
        if owner_kit is not None and isinstance(bonus_key, str):
            bonus = _axis_bonus_record(
                owner_kit, bonus_key, axis.get("q_skill_level", 1),
                phase="FIRST_BEAT", actor_id=actor_id,
                source_action_id=axis.get("source_action_id"),
                trigger_action_id=event.get("source_action_id"),
                cause_damage_id=event.get("cause_damage_id"), target_id=target_id,
            )
            if bonus is not None:
                damage.append(bonus)
        return "FIRST_BEAT"
    elif axis.get("first_beat") and not axis.get("second_beat") and time_ms <= axis.get("second_beat_deadline_ms", -1) and actor_kit.combat_identity.element == "frost" and slot in {"support", "e", "q"}:
        axis["second_beat"] = {"actor_id": actor_id, "source_action_id": event.get("source_action_id"), "at_ms": time_ms}
        axis["status"] = "COMPLETED"
        owner_id = axis["owner_actor_id"]
        owner_kit = by_character.get(owner_id)
        mode_details = axis.get("mode_details", {})
        bonus_key = mode_details.get("second_beat_damage_bonus_key") if isinstance(mode_details, dict) else None
        if owner_kit is not None and isinstance(bonus_key, str):
            bonus = _axis_bonus_record(
                owner_kit, bonus_key, axis.get("q_skill_level", 1),
                phase="SECOND_BEAT", actor_id=actor_id,
                source_action_id=axis.get("source_action_id"),
                trigger_action_id=event.get("source_action_id"),
                cause_damage_id=event.get("cause_damage_id"), target_id=target_id,
            )
            if bonus is not None:
                damage.append(bonus)
        c6 = next((item for item in owner_kit.constellations if item.get("id") == "C6"), None) if owner_kit is not None else None
        c6_combat = c6.get("combat_modifiers") if isinstance(c6, dict) else None
        c6_axis = c6_combat.get("axis") if isinstance(c6_combat, dict) else None
        followup_config = c6_axis.get("followup_damage") if isinstance(c6_axis, dict) else None
        if (
            axis.get("legal_reaction")
            and not axis.get("c6_followup_awarded")
            and owner_kit is not None
            and int(constellation_map.get(owner_id, 0)) >= 6
            and isinstance(followup_config, dict)
            and followup_config.get("condition") == "legal_reaction_and_second_beat"
            and followup_config.get("maximum_triggers_per_axis") == 1
        ):
            q_level = axis.get("q_skill_level") or _effective_skill_level(level_map, owner_id, "q", constellation_map.get(owner_id, 0))
            multiplier_key = followup_config.get("source_multiplier_key")
            base_followup = (
                _scaled_value(owner_kit.skills["q"], multiplier_key, q_level)
                if isinstance(multiplier_key, str)
                else None
            )
            ratio = followup_config.get("ratio")
            followup = (
                base_followup * float(ratio)
                if base_followup is not None
                and isinstance(ratio, (int, float))
                and not isinstance(ratio, bool)
                else None
            )
            if followup is not None:
                damage.append({"effect_id": "c6-followup", "amount_percent_atk": followup, "source_skill_id": "c6_followup", "owner_actor_id": owner_id, "actor_id": actor_id, "source_action_id": axis.get("source_action_id"), "cause_damage_id": f"derived_{event.get('cause_damage_id', 'hit')}_c6", "target_id": target_id, "derived": True})
                axis["c6_followup_awarded"] = True
        states.pop("axis", None)
        return "SECOND_BEAT"
    return None


def _invalidate_target(event, kits, states, constellation_map):
    target_id = event.get("target_id")
    replacement = event.get("replacement_target_id")
    axis = states.get("axis")
    if not axis or axis.get("target_id") != target_id:
        return {"outcome": "ACCEPTED", "reason": "没有依赖该目标的活动排轴。"}
    owner_id = axis.get("owner_actor_id")
    owner_kit = next((kit for kit in kits if kit.character_id == owner_id), None)
    c2 = next((item for item in owner_kit.constellations if item.get("id") == "C2"), None) if owner_kit is not None else None
    c2_combat = c2.get("combat_modifiers") if isinstance(c2, dict) else None
    c2_axis = c2_combat.get("axis") if isinstance(c2_combat, dict) else None
    reassignment_enabled = (
        isinstance(c2_axis, dict)
        and c2_axis.get("target_reassignment_on_target_invalidated") is True
    )
    if (
        owner_kit is None
        or int(constellation_map.get(owner_id, 0)) < 2
        or not reassignment_enabled
        or not isinstance(replacement, str)
        or axis.get("reassigned")
    ):
        states.pop("axis", None)
        return {"outcome": "ACCEPTED", "reason": "目标失效后排轴结束；没有合法的一次性重排资格。"}
    axis["target_id"] = replacement
    axis["reassigned"] = True
    axis["first_beat"] = None
    axis["second_beat"] = None
    return {"outcome": "EXPERIMENTAL", "reason": "按 C2 一次性目标重排约束更新；旧目标状态未继承。", "new_target_id": replacement}


def _skill_multiplier(skill: CombatSkillV2, level: int) -> float | None:
    values = [_scaled_value(skill, key, level) for key in skill.level_scaling]
    numeric = [value for value in values if value is not None]
    return sum(numeric) if numeric else None


def _skill_direct_multiplier(skill: CombatSkillV2, slot: str, level: int) -> float | None:
    direct_values = [
        _scaled_value(skill, effect.details.get("multiplier_key"), level)
        for effect in skill.effects
        if effect.event == "direct_hit" and effect.operation == "deal_damage"
    ]
    resolved = [value for value in direct_values if value is not None]
    if resolved:
        return sum(resolved)
    source_multiplier = skill.source_details.get("multiplier_key")
    if isinstance(source_multiplier, str):
        return _scaled_value(skill, source_multiplier, level)
    if slot == "basic_attack":
        hits = skill.source_details.get("hits")
        keys = [hit.get("multiplier_key") for hit in hits if isinstance(hit, dict) and isinstance(hit.get("multiplier_key"), str)] if isinstance(hits, list) else []
        values = [_scaled_value(skill, key, level) for key in keys]
        numeric = [value for value in values if value is not None]
        return sum(numeric) if numeric else None
    return None


def _scaled_value(skill: CombatSkillV2, key: str | None, level: int) -> float | None:
    values = skill.level_scaling.get(key) if key else None
    if not isinstance(values, list) or not 1 <= level <= len(values):
        return None
    value = values[level - 1]
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _effective_skill_level(level_map, actor_id, slot, constellation, *, r_configured=False):
    value = level_map.get(actor_id, {}).get(slot, 1) if isinstance(level_map.get(actor_id, {}), dict) else 1
    base = value if isinstance(value, int) and not isinstance(value, bool) else 1
    base = min(max(base, 1), 12)
    c = constellation if isinstance(constellation, int) and not isinstance(constellation, bool) else 0
    receives_constellation_bonus = slot in CONSTELLATION_3_SKILL_SLOTS_WITHOUT_R or (
        slot == "r" and r_configured
    )
    return min(
        MAX_SKILL_LEVEL,
        base + (
            CONSTELLATION_3_SKILL_LEVEL_BONUS
            if c >= 3 and receives_constellation_bonus
            else 0
        ),
    )


def _team_meter_cap(kits, team_rules):
    configured = team_rules.get("support_meter_cap")
    if isinstance(configured, (int, float)) and not isinstance(configured, bool) and configured >= 0:
        return float(configured)
    for kit in kits:
        meter = kit.team_synergy.get("support_meter")
        if isinstance(meter, dict) and isinstance(meter.get("cap"), (int, float)):
            return float(meter["cap"])
    return 0.0


def _initial_resource_state(kits, team_rules):
    configured = team_rules.get("resource_values", {})
    if not isinstance(configured, Mapping):
        raise _request_error("team_rules.resource_values 必须是按角色 ID 分组的对象。")
    values: dict[str, dict[str, float]] = {}
    caps: dict[str, dict[str, float | None]] = {}
    for kit in kits:
        configured_actor_values = configured.get(kit.character_id, {})
        if not isinstance(configured_actor_values, Mapping):
            raise _request_error("team_rules.resource_values 中的角色值必须是对象。")
        actor_values: dict[str, float] = {}
        actor_caps: dict[str, float | None] = {}
        resource_specs = list(kit.resources)
        if kit.mechanic_program is not None:
            declared = {item.get("resource_id"): item for item in resource_specs}
            for spec in kit.mechanic_program.resources:
                if spec.resource_id not in declared:
                    resource_specs.append({"resource_id": spec.resource_id, "cap": spec.cap})
                elif declared[spec.resource_id].get("cap") != spec.cap:
                    raise _request_error("SkillKit 和通用程序的同名资源容量不一致。")
        for resource in resource_specs:
            resource_id = resource.get("resource_id")
            if not isinstance(resource_id, str):
                continue
            cap = resource.get("cap")
            if cap is not None and (
                isinstance(cap, bool)
                or not isinstance(cap, (int, float))
                or not math.isfinite(float(cap))
                or cap < 0
            ):
                raise _request_error(f"资源 {resource_id} 的容量配置无效。")
            initial = configured_actor_values.get(resource_id, 0)
            if (
                isinstance(initial, bool)
                or not isinstance(initial, (int, float))
                or not math.isfinite(float(initial))
                or initial < 0
                or (cap is not None and initial > cap)
            ):
                raise _request_error(f"资源 {resource_id} 的初始值无效或超过容量。")
            actor_values[resource_id] = float(initial)
            actor_caps[resource_id] = float(cap) if cap is not None else None
        if set(configured_actor_values) - set(actor_values):
            raise _request_error("team_rules.resource_values 引用了角色未声明的资源。")
        values[kit.character_id] = actor_values
        caps[kit.character_id] = actor_caps
    if set(configured) - set(values):
        raise _request_error("team_rules.resource_values 引用了队伍外的角色。")
    return values, caps


def _plan_resource_changes(
    rules,
    *,
    trigger,
    actor_id,
    action_id,
    resources,
    resource_caps,
    used_resource_awards,
):
    planned: list[dict[str, Any]] = []
    projected = dict(resources.get(actor_id, {}))
    for rule in rules:
        if rule.get("trigger") != trigger:
            continue
        operation = rule.get("operation")
        if operation not in {"gain", "spend", "cost"}:
            continue
        resource_id = rule.get("resource_id")
        amount = rule.get("amount")
        if (
            not isinstance(resource_id, str)
            or resource_id == "support_meter"
            or isinstance(amount, bool)
            or not isinstance(amount, (int, float))
            or not math.isfinite(float(amount))
            or amount < 0
        ):
            return [], "资源动作引用、金额或结算类型无效。"
        award_key = (action_id, resource_id, operation)
        if award_key in used_resource_awards:
            continue
        current = projected.get(resource_id)
        if current is None:
            return [], "动作引用了未在角色资源表中声明的资源。"
        if operation in {"spend", "cost"} and current < float(amount):
            return [], f"资源 {resource_id} 不足，动作未结算。"
        next_value = current + float(amount) if operation == "gain" else current - float(amount)
        cap = resource_caps.get(actor_id, {}).get(resource_id)
        if operation == "gain" and cap is not None:
            next_value = min(next_value, cap)
        projected[resource_id] = next_value
        planned.append({
            "resource_id": resource_id,
            "operation": operation,
            "amount": float(amount),
            "before": current,
            "after": next_value,
            "source_action_id": action_id,
        })
    return planned, None


def _commit_resource_changes(changes, actor_id, action_id, resources, used_resource_awards):
    for change in changes:
        resource_id = change["resource_id"]
        operation = change["operation"]
        resources[actor_id][resource_id] = change["after"]
        used_resource_awards.add((action_id, resource_id, operation))


def _restore_charges(time_ms, charges, recovery, maxima):
    for key, deadlines in recovery.items():
        due = [deadline for deadline in deadlines if deadline <= time_ms]
        recovery[key] = [deadline for deadline in deadlines if deadline > time_ms]
        if due:
            charges[key] = min(charges.get(key, 0) + len(due), maxima.get(key, 1))


def _expire_states(time_ms, states):
    expired: list[dict[str, str]] = []
    messages = {
        "AXIS_TOTAL_WINDOW_EXPIRED": "排轴总有效窗口已过期。",
        "AXIS_FIRST_BEAT_WINDOW_EXPIRED": "排轴第一拍窗口已过期。",
        "AXIS_SECOND_BEAT_WINDOW_EXPIRED": "第一拍后的第二拍间隔窗口已过期。",
        "STATE_EXPIRED": "状态已超过其有效期。",
    }
    for state_id, state in list(states.items()):
        reason = None
        if state_id == "axis":
            total_deadline = state.get("expires_at_ms")
            first_beat = state.get("first_beat")
            if isinstance(total_deadline, int) and total_deadline <= time_ms:
                reason = "AXIS_TOTAL_WINDOW_EXPIRED"
            elif not first_beat and time_ms > state.get("first_beat_deadline_ms", total_deadline):
                reason = "AXIS_FIRST_BEAT_WINDOW_EXPIRED"
            elif first_beat and not state.get("second_beat") and time_ms > state.get("second_beat_deadline_ms", total_deadline):
                reason = "AXIS_SECOND_BEAT_WINDOW_EXPIRED"
        else:
            deadline = state.get("expires_at_ms")
            if isinstance(deadline, int) and deadline <= time_ms:
                reason = "STATE_EXPIRED"
        if reason is not None:
            states.pop(state_id, None)
            expired.append({"state_id": state_id, "reason": reason, "message": messages[reason]})
    return expired


def _event_result(index, event, outcome, reason):
    return {"index": index, "kind": event.get("kind") if isinstance(event, dict) else None, "outcome": outcome, "reason": reason}


def _draft_payload(record) -> dict[str, Any]:
    return {
        "schema_version": "combat-skillkit-draft-record/2.0",
        "draft_id": record.draft_id,
        "character_id": record.character_id,
        "source_fingerprint": record.source_fingerprint,
        "kit": record.payload,
        "review": record.review,
        "review_state": record.review_state,
        "revision": record.revision,
        "created_at": record.created_at,
        "updated_at": record.updated_at,
    }


def _validate_kit(value: Any) -> CombatSkillKitV2:
    try:
        kit = CombatSkillKitV2.model_validate(value)
        if not _SAFE_CHARACTER_ID.fullmatch(kit.character_id):
            raise ValueError("character_id must use a bounded identifier format")
        return kit
    except Exception as error:
        raise WebApplicationError(
            "COMBAT_SKILLKIT_SCHEMA_INVALID",
            "Combat SkillKit V2 结构不符合要求。",
            status_code=422, stage="combat_schema", retryable=False,
            details={"exception_type": type(error).__name__},
        ) from None


def _missing_ai_generation_fields(
    kit: CombatSkillKitV2,
    scope: list[str],
) -> list[str]:
    """Return contract paths which prevent a requested AI proposal from being useful."""

    full_skillkit_requested = "all" in scope
    selected_slots = (
        set(REQUIRED_SKILL_SLOTS)
        if full_skillkit_requested
        else {
            item.split(".", 1)[1]
            for item in scope
            if item.startswith("skills.")
            and item.split(".", 1)[1] in ALL_SKILL_SLOTS
        }
    )
    missing: list[str] = []
    for slot in sorted(selected_slots):
        skill = kit.skills[slot]
        path = f"skills.{slot}"
        if slot == "r" and skill.status == "NO_SKILL":
            continue
        if skill.status != "DEFINED":
            missing.append(f"{path}.status")
            continue
        if not skill.name or not skill.name.strip():
            missing.append(f"{path}.name")
        if not skill.description.strip():
            missing.append(f"{path}.description")
        if not skill.input_type or not skill.input_type.strip():
            missing.append(f"{path}.input_type")
        has_executable_mechanics = bool(
            skill.effects or skill.resource_rules or skill.state_transitions
        ) or any(
            mode.effects or mode.resource_rules or mode.state_transitions
            for mode in skill.modes.values()
        )
        if not has_executable_mechanics:
            missing.append(f"{path}.mechanics")
        if slot in {"e", "q"}:
            has_resource_cost = any(
                rule.get("operation") == "cost"
                and isinstance(rule.get("amount"), (int, float))
                and not isinstance(rule.get("amount"), bool)
                and rule.get("amount") >= 0
                for rule in skill.resource_rules
            )
            if skill.cooldown_seconds is None and skill.charges is None and not has_resource_cost:
                missing.append(f"{path}.activation_cost")

    if full_skillkit_requested or "combat_identity" in scope:
        if kit.combat_identity.element not in _KNOWN_ELEMENTS:
            missing.append("combat_identity.element")
        if kit.combat_identity.combat_profession not in _KNOWN_PROFESSIONS:
            missing.append("combat_identity.combat_profession")
        if kit.combat_identity.team_role not in _TEAM_ROLE_VALUES:
            missing.append("combat_identity.team_role")

    if full_skillkit_requested or "constellations" in scope:
        expected_ids = [f"C{number}" for number in range(1, 7)]
        by_id = {
            item.get("id"): item
            for item in kit.constellations
            if isinstance(item, dict) and isinstance(item.get("id"), str)
        }
        for constellation_id in expected_ids:
            item = by_id.get(constellation_id)
            if item is None:
                missing.append(f"constellations.{constellation_id}")
                continue
            if not isinstance(item.get("name"), str) or not item["name"].strip():
                missing.append(f"constellations.{constellation_id}.name")
            if not isinstance(item.get("effect"), str) or not item["effect"].strip():
                missing.append(f"constellations.{constellation_id}.effect")

    if full_skillkit_requested:
        for slot in ("basic_attack", "e", "q"):
            if not kit.skills[slot].level_scaling:
                missing.append(f"skills.{slot}.level_scaling")
        if kit.skills["r"].status not in {"DEFINED", "NO_SKILL"}:
            missing.append("skills.r.status")
    elif "level_scaling" in scope:
        if not any(skill.level_scaling for skill in kit.skills.values()):
            missing.append("skills.*.level_scaling")

    return missing


def _apply_design_scope(current: dict[str, Any], generated: dict[str, Any], scope: list[str]) -> dict[str, Any]:
    if "all" in scope:
        return generated
    allowed_slots = {item.split(".", 1)[1] for item in scope if item.startswith("skills.") and item.split(".", 1)[1] in ALL_SKILL_SLOTS}
    result = copy.deepcopy(current)
    for slot in allowed_slots:
        result["skills"][slot] = generated["skills"][slot]
    for field in {"combat_identity", "resources", "states", "triggers", "timelines", "level_scaling", "constellations", "team_synergy"}:
        if field in scope:
            result[field] = generated[field]
    return result


def _usage_summary(invocation):
    if invocation is None or invocation.usage is None:
        return None
    usage = invocation.usage
    return {
        "input_tokens": usage.input_tokens,
        "output_tokens": usage.output_tokens,
        "total_tokens": usage.total_tokens,
    }


def _validate_ai_skillkit_response(proposal: Mapping[str, Any]) -> CombatSkillKitV2:
    """Require an explicit version for new AI output while saved kits stay compatible."""

    if "schema_version" not in proposal:
        raise ValidationError.from_exception_data(
            CombatSkillKitV2.__name__,
            [{"type": "missing", "loc": ("schema_version",), "input": None}],
        )
    return CombatSkillKitV2.model_validate(proposal)


def _aggregate_usage_summary(
    invocations: tuple[ModelInvocationAudit, ...],
) -> dict[str, int | None] | None:
    summaries = [_usage_summary(invocation) for invocation in invocations]
    known_summaries = [summary for summary in summaries if summary is not None]
    if not known_summaries:
        return None
    return {
        key: (
            sum(summary[key] for summary in summaries if summary is not None)
            if len(known_summaries) == len(invocations)
            and all(summary[key] is not None for summary in known_summaries)
            else None
        )
        for key in ("input_tokens", "output_tokens", "total_tokens")
    }


def _provider_invocation_attempt_count(
    invocations: tuple[ModelInvocationAudit, ...],
) -> int | None:
    if not invocations:
        return None
    counts: list[int] = []
    for invocation in invocations:
        if invocation.attempts:
            counts.append(len(invocation.attempts))
        elif invocation.attempts_completed is not None:
            counts.append(invocation.attempts_completed)
        else:
            return None
    return sum(counts)


def _build_scoped_skillkit_repair_prompt(
    prompt: AgentPrompt,
    original_proposal: Mapping[str, Any],
    field_errors: list[dict[str, Any]],
) -> tuple[AgentPrompt | None, str | None]:
    """Prepare one privacy-safe, schema-directed repair for a scoped proposal."""

    authoring_payload = dict(prompt.authoring_payload or {})
    scope = authoring_payload.get("scope")
    current_skillkit = authoring_payload.get("current_skillkit")
    if not isinstance(scope, list) or not isinstance(current_skillkit, Mapping):
        return None, "REPAIR_CONTEXT_UNAVAILABLE"

    repair_payload = {
        "schema_version": "combat-skillkit-scoped-repair/1.0",
        "response_contract": prompt.response_format,
        "requested_scope": list(scope),
        "original_proposal": copy.deepcopy(dict(original_proposal)),
        "field_errors": copy.deepcopy(field_errors),
        "completed_stage_context": {
            "workflow": "scoped_skillkit_edit",
            "stages_completed": [],
            "current_skillkit": copy.deepcopy(dict(current_skillkit)),
        },
        "repair_instructions": [
            "只修复当前 CombatSkillKit V2 契约错误，返回完整的契约根对象。",
            "保留原提案中所有有效技能与机制内容；不得删除机制来绕过校验。",
            "只修改 requested_scope 指定的字段，其他内容保持原样。",
            "结合 field_errors 修复缺失字段、类型错误和不允许的额外字段。",
        ],
    }
    try:
        encoded = json.dumps(repair_payload, ensure_ascii=False, separators=(",", ":"))
        if len(encoded.encode("utf-8")) > 300_000:
            return None, "REPAIR_PROMPT_TOO_LARGE"
    except (TypeError, ValueError):
        return None, "REPAIR_CONTEXT_INVALID"

    authoring_payload["bounded_skillkit_repair"] = repair_payload
    return replace(
        prompt,
        system_contract=(
            prompt.system_contract
            + " 这是一次有界结构纠错；遵守当前契约和修改范围，保留所有有效设计内容。"
        ),
        messages=(
            *prompt.messages,
            ConversationMessage(
                "user",
                "请按 bounded_skillkit_repair 修复当前结构化提案，仅返回完整契约对象。",
            ),
        ),
        session_id=f"{prompt.session_id}-auto-repair",
        turn_number=prompt.turn_number + 1,
        authoring_payload=authoring_payload,
        invocation_purpose=f"{prompt.invocation_purpose}_repair",
    ), None


def _safe_repair_failure_summary(
    error: BaseException,
    *,
    response_contract: str,
    model_invocations: tuple[ModelInvocationAudit, ...],
    provider: str,
    model: str,
) -> dict[str, Any]:
    details = _ai_generation_failure_details(
        error,
        response_contract=response_contract,
        model_invocations=model_invocations,
        provider=provider,
        model=model,
    )
    safe_keys = (
        "failure_category",
        "reason_code",
        "exception_type",
        "provider_call_status",
        "provider_http_status",
        "provider_request_id",
        "response_mode",
        "attempt_count",
        "retry_count",
    )
    return {key: details[key] for key in safe_keys if key in details}


def _ai_generation_failure_details(
    error: BaseException | None,
    *,
    response_contract: str,
    model_invocations: tuple[ModelInvocationAudit, ...] = (),
    provider: str | None = None,
    model: str | None = None,
    reason_code: str | None = None,
    failure_category: str | None = None,
    field_errors: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Project only safe invocation metadata into a failed AI response."""

    audit = model_invocations[-1] if model_invocations else None
    attempt = audit.attempts[-1] if audit and audit.attempts else None
    usage = (audit.usage if audit else None) or (attempt.usage if attempt else None)
    finish_reason = audit.finish_reason if audit else None
    if finish_reason not in {"stop", "tool_calls", "length", "content_filter", "null"}:
        finish_reason = "other" if finish_reason is not None else None

    if reason_code is None:
        reason_code = _model_failure_reason_code(error, audit)
    if failure_category is None:
        if isinstance(error, ModelMalformedResponseError):
            failure_category = (
                "provider_response"
                if reason_code == "PROVIDER_RESPONSE_ENVELOPE_INVALID"
                else "response_contract"
            )
        elif isinstance(error, ModelOutputTruncatedError):
            failure_category = "response_truncated"
        else:
            failure_category = "provider"

    details: dict[str, Any] = {
        "failure_category": failure_category,
        "failure_stage": "ai_response" if failure_category in {
            "response_contract", "provider_response", "response_truncated", "schema_validation"
        } else "ai_provider",
        "reason_code": reason_code,
        "exception_type": type(error).__name__ if error is not None else None,
        "response_contract": response_contract,
        "provider": audit.provider if audit else provider,
        "model": audit.model if audit else model,
        "response_mode": audit.response_contract if audit else None,
        "provider_call_status": _provider_call_status(audit, attempt),
        "provider_http_status": (
            attempt.http_status if attempt and attempt.http_status is not None
            else audit.provider_status_code if audit else None
        ),
        "provider_request_id": (
            attempt.provider_request_id if attempt and attempt.provider_request_id
            else audit.provider_request_id if audit else None
        ),
        "request_elapsed_ms": round(audit.latency_ms, 3) if audit else None,
        "attempt_count": (
            len(audit.attempts) if audit and audit.attempts
            else audit.attempts_completed if audit else None
        ),
        "retry_count": audit.retry_count if audit else None,
        "finish_reason": finish_reason,
        "usage": (
            {
                "input_tokens": usage.input_tokens,
                "output_tokens": usage.output_tokens,
                "total_tokens": usage.total_tokens,
            }
            if usage
            else None
        ),
    }
    if (
        isinstance(error, ModelMalformedResponseError)
        and finish_reason == "length"
        and reason_code == "INVALID_JSON"
    ):
        details["parser_reason_code"] = reason_code
        details["reason_code"] = "OUTPUT_TRUNCATED"
        details["failure_category"] = "response_truncated"
        details["failure_stage"] = "ai_response"
    if field_errors is not None:
        details["field_errors"] = field_errors
        details["field_paths"] = [item["field_path"] for item in field_errors]
    return details


def _model_failure_reason_code(
    error: BaseException | None,
    audit: ModelInvocationAudit | None,
) -> str:
    if isinstance(error, ModelMalformedResponseError):
        return error.reason_code
    if isinstance(error, ModelOutputTruncatedError):
        return "OUTPUT_TRUNCATED"
    if isinstance(error, ModelAuthenticationError):
        return "PROVIDER_AUTHENTICATION_FAILED"
    if isinstance(error, ModelTimeoutError):
        return "PROVIDER_TIMEOUT"
    if isinstance(error, ModelRateLimitError):
        return "PROVIDER_RATE_LIMITED"
    if isinstance(error, ModelUnavailableError):
        return "PROVIDER_UNAVAILABLE"
    if isinstance(error, ModelContextLimitError):
        return "PROVIDER_CONTEXT_LIMIT"
    if isinstance(error, ModelRefusalError):
        return "PROVIDER_REFUSAL"
    if isinstance(error, ModelConfigurationError):
        return "PROVIDER_CONFIGURATION_INVALID"
    if isinstance(error, ModelProviderError):
        attempt = audit.attempts[-1] if audit and audit.attempts else None
        if attempt and attempt.error_code == "network":
            return "PROVIDER_NETWORK_FAILURE"
    return "PROVIDER_REQUEST_FAILED"


def _model_failure_message(error: BaseException) -> str:
    messages = (
        (ModelAuthenticationError, "模型服务认证失败；没有生成技能组，请检查已保存的凭据。"),
        (ModelTimeoutError, "模型请求超时；没有生成技能组，本次没有自动重试。"),
        (ModelRateLimitError, "模型服务触发限流；没有生成技能组。"),
        (ModelUnavailableError, "模型服务暂不可用；没有生成技能组。"),
        (ModelContextLimitError, "请求超出模型上下文限制；没有生成技能组。"),
        (ModelRefusalError, "模型拒绝了本次请求；没有生成技能组。"),
        (ModelConfigurationError, "当前模型配置无法执行本次结构化生成。"),
    )
    for error_type, message in messages:
        if isinstance(error, error_type):
            return message
    if isinstance(error, ModelProviderError):
        return "模型服务请求失败；没有生成技能组，请查看安全诊断后再决定是否重试。"
    return "AI 技能组设计未完成；原草稿未修改，请查看安全诊断。"


def _provider_call_status(audit, attempt) -> str:
    if attempt is None:
        return "UNKNOWN"
    if attempt.http_status is not None or attempt.outcome in {"success", "response_received"}:
        return "RESPONSE_RECEIVED"
    return "FAILED"


_SAFE_VALIDATION_RULES: dict[str, tuple[str, str]] = {
    "damage, heal, and shield actions require a unit": (
        "ACTION_MAGNITUDE_UNIT_REQUIRED",
        "伤害、治疗或护盾动作必须声明数值单位。",
    ),
    "only magnitude actions may declare a unit": (
        "ACTION_UNIT_FORBIDDEN",
        "该动作类型不能声明数值单位。",
    ),
    "resource and state actions require a reference_id": (
        "ACTION_REFERENCE_REQUIRED",
        "资源或状态动作必须引用对应的 ID。",
    ),
    "this action kind cannot carry a reference_id": (
        "ACTION_REFERENCE_FORBIDDEN",
        "该动作类型不能携带资源或状态引用。",
    ),
    "NO_SKILL cannot contain a designed action": (
        "NO_SKILL_HAS_DESIGN",
        "未配置的技能槽不能包含已设计动作。",
    ),
    "defined skills require a name and concise description": (
        "DEFINED_SKILL_CONTENT_REQUIRED",
        "已设计技能必须包含名称和描述。",
    ),
    "defined skills require input, trigger, and loop role": (
        "DEFINED_SKILL_TRIGGER_REQUIRED",
        "已设计技能必须声明输入、触发条件和循环职责。",
    ),
    "defined skills require at least one executable mechanic": (
        "DEFINED_SKILL_MECHANIC_REQUIRED",
        "已设计技能至少需要一个可执行动作或模式。",
    ),
    "defined skills require at least one structured mechanic": (
        "DEFINED_SKILL_MECHANIC_REQUIRED",
        "已设计技能至少需要一个结构化动作或模式；不能用空白技能槽代替。",
    ),
    "FREE activation cannot also declare cooldown, charges, or an on_use cost": (
        "FREE_ACTIVATION_CONFLICT",
        "技能声明为无消耗，但同时包含冷却、充能或使用时资源消耗。",
    ),
    "non-growth mechanic parameters cannot declare a skill slot": (
        "NON_GROWTH_PARAMETER_SLOT_FORBIDDEN",
        "非成长参数不应指定技能槽；技能槽只用于等级成长查询。",
    ),
    "condition contains fields not allowed by its operator": (
        "CONDITION_OPERAND_NOT_ALLOWED",
        "条件包含当前操作符不接受的字段。",
    ),
    "skill_slot condition is missing a required operand": (
        "CONDITION_REQUIRED_OPERAND_MISSING",
        "技能槽条件必须指定匹配范围。",
    ),
    "state_increment contains incompatible operands": (
        "OPERATION_OPERAND_NOT_ALLOWED",
        "增加状态计数的操作不能再声明方向字段。",
    ),
    "numeric effects require a parameter ID and unit": (
        "EFFECT_NUMERIC_OPERAND_REQUIRED",
        "数值效果必须同时声明 amount_parameter_id 和 unit。",
    ),
    "numeric conditions require exactly one literal or parameter reference": (
        "NUMERIC_CONDITION_OPERAND_REQUIRED",
        "数值条件必须且只能使用一个数值常量或参数引用；字符串比较应使用字符串匹配操作符。",
    ),
    "numeric condition literal must be a number": (
        "NUMERIC_CONDITION_LITERAL_TYPE_INVALID",
        "数值条件的字面量必须是数字；字符串相等/不等应使用字符串精确匹配操作符。",
    ),
    "skill mode names must be unique": (
        "SKILL_MODE_NAME_DUPLICATE",
        "同一技能的模式名称不能重复。",
    ),
    "skill numeric fields must be unique": (
        "SKILL_NUMERIC_FIELD_DUPLICATE",
        "同一技能的数值字段不能重复。",
    ),
    "event-bound states require an explicit exit event": (
        "EVENT_BOUND_STATE_EXIT_REQUIRED",
        "事件状态必须声明明确的退出事件。",
    ),
    "event-bound states require an expiry timing intent": (
        "EVENT_BOUND_STATE_EXIT_REQUIRED",
        "事件状态必须声明明确的语义失效时机。",
    ),
    "timed state expiry is supplied by Stage C": (
        "TIMED_STATE_EXIT_FORBIDDEN",
        "定时状态的结束时间由数值阶段提供，不能填写事件退出条件。",
    ),
    "level_1 growth anchor must equal one": (
        "GROWTH_ANCHOR_LEVEL_1_INVALID",
        "等级 1 成长系数必须固定为 1。",
    ),
    "growth anchors must be finite positive decimals": (
        "GROWTH_ANCHOR_VALUE_INVALID",
        "成长锚点必须是有限正数。",
    ),
    "growth anchor factors must be finite positive decimals": (
        "GROWTH_ANCHOR_VALUE_INVALID",
        "自定义成长锚点必须是有限正数。",
    ),
    "custom growth anchors must include levels 6, 12, and 15 exactly once": (
        "GROWTH_ANCHOR_LEVELS_INVALID",
        "自定义曲线必须分别提供等级 6、12、15 的锚点，不能重复或缺失。",
    ),
    "custom growth curves cannot replace the standard curve ID": (
        "GROWTH_CURVE_ID_RESERVED",
        "自定义曲线 ID 不能占用标准曲线 ID。",
    ),
    "custom growth target IDs must be unique": (
        "GROWTH_TARGET_ID_DUPLICATE",
        "同一条自定义曲线不能重复列出目标 ID。",
    ),
    "Stage B must define all five required slots and an explicit R decision": (
        "SKILL_SLOTS_INCOMPLETE",
        "技能机制提案必须包含五个必备技能槽和明确的 R 决策。",
    ),
    "all five required slots must be designed": (
        "REQUIRED_SKILL_UNRESOLVED",
        "普攻、被动、E、Q 和 Support 必须全部完成设计。",
    ),
    "state IDs must be unique": (
        "STATE_ID_DUPLICATE",
        "状态 ID 不能重复。",
    ),
    "Stage B exceeds its bounded action or mode count": (
        "SKILL_IR_COMPLEXITY_LIMIT",
        "技能动作或模式数量超过当前提案契约上限。",
    ),
}

_SAFE_VALIDATION_TYPES: dict[str, tuple[str, str]] = {
    "missing": ("FIELD_REQUIRED", "缺少必填字段。"),
    "string_type": ("FIELD_TYPE_STRING", "该字段必须是文本。"),
    "int_type": ("FIELD_TYPE_INTEGER", "该字段必须是整数。"),
    "float_type": ("FIELD_TYPE_NUMBER", "该字段必须是数字。"),
    "decimal_type": ("FIELD_TYPE_NUMBER", "该字段必须是数字。"),
    "decimal_parsing": ("FIELD_TYPE_NUMBER", "该字段必须是可解析的十进制数值。"),
    "list_type": ("FIELD_TYPE_LIST", "该字段必须是列表。"),
    "dict_type": ("FIELD_TYPE_OBJECT", "该字段必须是对象。"),
    "model_type": ("FIELD_TYPE_OBJECT", "该字段必须是对象。"),
    "literal_error": ("FIELD_VALUE_NOT_ALLOWED", "该字段的值不在允许范围内。"),
    "extra_forbidden": ("FIELD_NOT_ALLOWED", "响应包含当前契约不允许的字段。"),
    "too_long": ("COLLECTION_LIMIT_EXCEEDED", "列表项目数量超过契约上限。"),
    "too_short": ("COLLECTION_MINIMUM_NOT_MET", "列表项目数量未达到契约下限。"),
    "union_tag_invalid": ("DISCRIMINATOR_VALUE_INVALID", "判别字段的值不属于允许的结构类型。"),
    "union_tag_not_found": ("DISCRIMINATOR_REQUIRED", "缺少区分结构类型所需的判别字段。"),
}

_SAFE_VALIDATION_TYPE_FALLBACK = (
    "SCHEMA_RULE_NOT_CLASSIFIED",
    "字段未满足结构约束；具体规则无法安全归类。",
)


def _safe_validation_field_errors(
    error: ValidationError,
    response_payload: Mapping[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Return bounded, allowlisted rule explanations without model values."""

    validation_errors = error.errors(
        include_input=False,
        include_context=True,
        include_url=False,
    )[:32]
    result: list[dict[str, Any]] = []
    for item in validation_errors:
        parts: list[str] = []
        for part in item.get("loc", ())[:12]:
            if isinstance(part, int) and not isinstance(part, bool) and part >= 0:
                if parts:
                    parts[-1] = f"{parts[-1]}[{part}]"
                else:
                    parts.append(f"[{part}]")
                continue
            if not isinstance(part, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]{0,63}", part):
                parts.append("unknown_field")
                continue
            if re.search(r"authorization|bearer|api[_-]?key|secret|password|token", part, re.IGNORECASE):
                parts.append("unknown_field")
                continue
            parts.append(part)
        field_path = ".".join(parts) or "$"
        location = tuple(item.get("loc", ())[:12])
        error_type = item.get("type")
        if not isinstance(error_type, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", error_type):
            error_type = "validation_error"
        context = item.get("ctx")
        context_error = context.get("error") if isinstance(context, Mapping) else None
        rule_detail = (
            _SAFE_VALIDATION_RULES.get(str(context_error))
            if isinstance(context_error, Exception)
            else None
        )
        # Operation validator messages are generated from the finite operation
        # vocabulary. Match the actual node as well, so arbitrary model text is
        # never copied into a diagnostic or mistaken for a trusted rule.
        node = _safe_value_at_path(response_payload, location)
        if rule_detail is None and isinstance(context_error, Exception) and isinstance(node, Mapping):
            operation = node.get("operation")
            if isinstance(operation, str) and mechanic_operation_allowed_fields(operation):
                if str(context_error) == f"{operation} is missing a required operand":
                    rule_detail = (
                        "OPERATION_REQUIRED_OPERAND_MISSING",
                        "操作缺少该操作类型必需的字段。",
                    )
                elif str(context_error) == f"{operation} contains incompatible operands":
                    rule_detail = (
                        "OPERATION_OPERAND_NOT_ALLOWED",
                        "操作包含该操作类型不允许的字段。",
                    )
        if (
            error_type == "value_error"
            and isinstance(context_error, Exception)
            and "SHARED_OPERATION_EXPECTATION_IDS_" in str(context_error)
        ):
            shared_binding_errors = _safe_shared_binding_validation_errors(
                response_payload,
                location,
            )
            if shared_binding_errors:
                result.extend(shared_binding_errors)
                continue
        if rule_detail is not None:
            rule_code, message = rule_detail
            repairability = "MANUAL_REVIEW_REQUIRED"
        else:
            rule_code, message = _SAFE_VALIDATION_TYPES.get(
                error_type,
                _SAFE_VALIDATION_TYPE_FALLBACK,
            )
            repairability = "NOT_ASSESSED"
        expected_type = _expected_json_type(error_type, location)
        if rule_code.startswith("GROWTH_ANCHOR") or rule_code.startswith("GROWTH_CURVE"):
            expected_type = "包含合法锚点与目标引用的曲线对象"
        field_error_path = field_path[:256]
        actual_location = location
        if rule_code == "EVENT_BOUND_STATE_EXIT_REQUIRED" and re.fullmatch(r"states\[\d+\]", field_path):
            field_error_path = f"{field_path}.expires_on_intent"[:256]
            actual_location = (*location, "expires_on_intent")
            expected_type = "合法的语义失效时机"
        if rule_code == "NUMERIC_CONDITION_LITERAL_TYPE_INVALID":
            field_error_path = f"{field_path}.literal_value"[:256]
            actual_location = (*location, "literal_value")
            expected_type = "数字"
            condition_node = _safe_value_at_path(response_payload, location)
            if (
                isinstance(condition_node, Mapping)
                and condition_node.get("operator") == "event_parameter_compare"
                and isinstance(condition_node.get("literal_value"), str)
                and condition_node.get("comparison") in {"eq", "ne"}
                and isinstance(condition_node.get("parameter_key"), str)
            ):
                repairability = "DETERMINISTIC_NORMALIZATION_AVAILABLE"
        field_error = {
            "field_path": field_error_path,
            "error_type": error_type,
            "rule_code": rule_code,
            "validation_rule_id": rule_code,
            "message": message,
            "expected_type": expected_type,
            "actual_type": _json_type_at_path(response_payload, actual_location),
            "expected": expected_type,
            "validation_message": message,
            "repair_guidance": _repair_guidance_for(rule_code, error_type),
            "repairability": repairability,
            "automatic_repair": (
                "AVAILABLE"
                if repairability == "DETERMINISTIC_NORMALIZATION_AVAILABLE"
                else "NOT_ATTEMPTED"
            ),
        }
        allowed_values = _safe_allowed_values(error_type, context)
        if allowed_values:
            field_error["allowed_values"] = allowed_values
        field_error.update(_safe_validation_shape_details(
            error_type,
            location,
            response_payload,
            context,
            rule_code,
        ))
        result.append(field_error)
    return result


def _safe_validation_shape_details(
    error_type: str,
    location: tuple[Any, ...],
    response_payload: Mapping[str, Any] | None,
    context: Mapping[str, Any] | None,
    rule_code: str,
) -> dict[str, str]:
    """Add schema-derived counts, operands and discriminators without values."""

    details: dict[str, str] = {}
    if error_type == "missing" and location and isinstance(location[-1], str):
        details["missing_fields"] = location[-1][:64]
    elif error_type == "extra_forbidden" and location and isinstance(location[-1], str):
        details["extra_fields"] = location[-1][:64]

    context = context if isinstance(context, Mapping) else {}
    for context_key, output_key in (
        ("actual_length", "actual_count"),
        ("max_length", "maximum_count"),
        ("min_length", "minimum_count"),
    ):
        value = context.get(context_key)
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            details[output_key] = str(value)

    node = _safe_value_at_path(response_payload, location)
    if not isinstance(node, Mapping):
        return details

    if "operator" in node and isinstance(node.get("operator"), str):
        operator = node["operator"]
        required = mechanic_condition_required_fields(operator)
        allowed = mechanic_condition_allowed_fields(operator)
        if allowed:
            details["discriminator_member"] = f"operator={operator}"[:100]
            present = _present_model_fields(node)
            missing = sorted(required - present)
            extra = sorted(present - allowed - {"operator"})
            if missing:
                details["missing_fields"] = ",".join(missing)[:256]
            if extra:
                details["extra_fields"] = ",".join(extra)[:256]

    if "operation" in node and isinstance(node.get("operation"), str):
        operation = node["operation"]
        allowed = mechanic_operation_allowed_fields(operation)
        if allowed:
            details["discriminator_member"] = f"operation={operation}"[:100]
            present = _present_model_fields(node)
            required = mechanic_operation_required_fields(operation)
            missing = sorted(required - present)
            extra = sorted(present - allowed)
            if missing:
                details["missing_fields"] = ",".join(missing)[:256]
            if extra:
                details["extra_fields"] = ",".join(extra)[:256]

    if "growth_scaled" in node:
        if node.get("growth_scaled") is True and node.get("skill_slot") is None:
            details["missing_fields"] = "skill_slot"
        elif node.get("growth_scaled") is False and node.get("skill_slot") is not None:
            details["extra_fields"] = "skill_slot"

    if rule_code == "EFFECT_NUMERIC_OPERAND_REQUIRED":
        missing = [name for name in ("amount_parameter_id", "unit") if node.get(name) is None]
        if missing:
            details["missing_fields"] = ",".join(missing)

    if rule_code == "DEFINED_SKILL_MECHANIC_REQUIRED":
        details["missing_fields"] = "actions_or_modes"
    elif rule_code == "FREE_ACTIVATION_CONFLICT":
        details["conflicting_fields"] = "activation_cost_mode,numeric_fields,actions"

    context_discriminator = context.get("discriminator")
    if isinstance(context_discriminator, str) and re.fullmatch(
        r"[A-Za-z_][A-Za-z0-9_]{0,63}", context_discriminator
    ):
        details["discriminator_field"] = context_discriminator
        expected_tags = context.get("expected_tags")
        if isinstance(expected_tags, str) and len(expected_tags) <= 256 and re.fullmatch(
            r"[A-Za-z0-9_.,| '\\-]+", expected_tags
        ):
            details["allowed_discriminator_members"] = expected_tags
        if isinstance(node.get(context_discriminator), str):
            details["discriminator_member"] = "UNRECOGNIZED"
    return details


def _safe_value_at_path(value: Any, location: tuple[Any, ...]) -> Any:
    current = value
    for part in location:
        if isinstance(current, Mapping) and isinstance(part, str):
            current = current.get(part)
        elif isinstance(current, list) and isinstance(part, int) and 0 <= part < len(current):
            current = current[part]
        else:
            return None
    return current


def _safe_shared_binding_validation_errors(
    response_payload: Mapping[str, Any] | None,
    location: tuple[Any, ...],
) -> list[dict[str, str]]:
    program = _safe_value_at_path(response_payload, location)
    if not isinstance(program, Mapping):
        return []
    bindings = program.get("feature_bindings")
    if not isinstance(bindings, list):
        return []
    claims: dict[tuple[str, str], list[tuple[int, int, list[str]]]] = {}
    for binding_index, binding in enumerate(bindings[:24]):
        if not isinstance(binding, Mapping):
            continue
        rule_id = binding.get("rule_id")
        operation_ids = binding.get("operation_ids")
        expectation_ids = binding.get("acceptance_expectation_ids", [])
        if not isinstance(rule_id, str) or not isinstance(operation_ids, list):
            continue
        if not isinstance(expectation_ids, list) or any(
            not isinstance(item, str) for item in expectation_ids
        ):
            expectation_ids = []
        for operation_index, operation_id in enumerate(operation_ids[:8]):
            if not isinstance(operation_id, str):
                continue
            claim = (rule_id, operation_id)
            claims.setdefault(claim, []).append((
                binding_index,
                operation_index,
                expectation_ids,
            ))
    diagnostics: list[dict[str, str]] = []
    for rows in claims.values():
        if len(rows) < 2:
            continue
        missing_expectations = any(not row[2] for row in rows)
        expectation_ids = [item for row in rows for item in row[2]]
        repeated_expectations = len(expectation_ids) != len(set(expectation_ids))
        if missing_expectations:
            reason_code = "SHARED_OPERATION_EXPECTATION_IDS_REQUIRED"
            message = "多个 Feature 共享同一规则操作时，每个 Feature 必须指定自己的验收期望 ID。"
            related_paths = [
                f"mechanic_program.feature_bindings[{row[0]}].acceptance_expectation_ids"
                for row in rows
                if not row[2]
            ]
        elif repeated_expectations:
            reason_code = "SHARED_OPERATION_EXPECTATION_IDS_NOT_DISTINCT"
            message = "共享规则操作的 Feature 必须使用互不重复的验收期望 ID。"
            related_paths = [
                f"mechanic_program.feature_bindings[{row[0]}].acceptance_expectation_ids"
                for row in rows
            ]
        else:
            continue
        diagnostics.append({
            "field_path": "mechanic_program.feature_bindings",
            "error_type": "value_error",
            "rule_code": reason_code,
            "validation_rule_id": reason_code,
            "message": message,
            "expected_type": "每个共享 Feature 都有唯一的 acceptance_expectation_ids",
            "actual_type": "object",
            "related_field_paths": ",".join(related_paths)[:512],
            "repairability": "MANUAL_REVIEW_REQUIRED",
            "automatic_repair": "NOT_ATTEMPTED",
        })
    return diagnostics[:8]


def _safe_validation_error_paths(error: ValidationError) -> list[str]:
    """Return sanitized Pydantic locations without expanding model values."""

    result = []
    for item in error.errors(include_input=False, include_context=False, include_url=False)[:32]:
        parts = []
        for part in item.get("loc", ())[:12]:
            if isinstance(part, int) and not isinstance(part, bool) and part >= 0:
                if parts:
                    parts[-1] = f"{parts[-1]}[{part}]"
                else:
                    parts.append(f"[{part}]")
            elif isinstance(part, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]{0,63}", part):
                if re.search(r"authorization|bearer|api[_-]?key|secret|password|token", part, re.IGNORECASE):
                    parts.append("unknown_field")
                else:
                    parts.append(part)
            else:
                parts.append("unknown_field")
        result.append(".".join(parts) or "$")
    return result


def _present_model_fields(node: Mapping[str, Any]) -> set[str]:
    return {
        key
        for key, value in node.items()
        if isinstance(key, str)
        and value is not None
        and not (key == "conditions" and isinstance(value, list) and not value)
    }


def _safe_stored_field_paths(details: Any) -> list[str]:
    if not isinstance(details, Mapping):
        return []
    paths = details.get("field_paths")
    if not isinstance(paths, list):
        return []
    return [
        path[:256]
        for path in paths[:32]
        if isinstance(path, str)
        and re.fullmatch(r"[A-Za-z0-9_.$\[\]-]{1,256}", path)
    ]


def _content_sha256(value: Any) -> str:
    """Hash canonical JSON to bind a repair revision to its immutable source."""

    try:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError):
        raise _request_error("修复内容不是合法的有限 JSON。") from None
    return hashlib.sha256(encoded).hexdigest()


def _stage_b_source_digest(artifact: Mapping[str, Any]) -> str:
    structured = artifact.get("structured_output")
    source = structured if isinstance(structured, Mapping) else artifact.get("raw_response")
    if not isinstance(source, (Mapping, str)):
        raise StageResponseArtifactError("REPAIR_SOURCE_CONTENT_MISSING")
    return _content_sha256(source)


def _feature_binding_repair_review_from_payload(
    candidate: Mapping[str, Any],
) -> list[dict[str, Any]]:
    """Project invalid raw bindings for repair UI without bypassing validation."""

    program = candidate.get("mechanic_program")
    if not isinstance(program, Mapping):
        return []
    parsed_rules: dict[str, MechanicRuleV1] = {}
    raw_rules_by_id: dict[str, Mapping[str, Any]] = {}
    raw_rules = program.get("rules")
    if isinstance(raw_rules, list):
        for raw_rule in raw_rules[:24]:
            if not isinstance(raw_rule, Mapping):
                continue
            rule_id = raw_rule.get("rule_id")
            if not isinstance(rule_id, str):
                continue
            raw_rules_by_id[rule_id] = raw_rule
            try:
                parsed_rules[rule_id] = MechanicRuleV1.model_validate(dict(raw_rule))
            except ValidationError:
                continue

    raw_bindings = program.get("feature_bindings")
    if not isinstance(raw_bindings, list):
        return []
    claims: dict[tuple[str, str], int] = {}
    projected_bindings: list[dict[str, Any]] = []
    for raw_binding in raw_bindings[:24]:
        if not isinstance(raw_binding, Mapping):
            continue
        try:
            binding = MechanicFeatureBindingV1.model_validate(dict(raw_binding))
            feature_id = binding.feature_id
            rule_id = binding.rule_id
            operation_ids = list(binding.operation_ids)
            acceptance_ids = list(binding.acceptance_expectation_ids)
        except ValidationError:
            feature_id = _bounded_text(raw_binding.get("feature_id"), 64)
            rule_id = _bounded_text(raw_binding.get("rule_id"), 64)
            raw_operations = raw_binding.get("operation_ids")
            operation_ids = (
                [_bounded_text(item, 64) for item in raw_operations[:8] if isinstance(item, str)]
                if isinstance(raw_operations, list)
                else []
            )
            raw_expectations = raw_binding.get("acceptance_expectation_ids")
            acceptance_ids = (
                [_bounded_text(item, 64) for item in raw_expectations[:8] if isinstance(item, str)]
                if isinstance(raw_expectations, list)
                else []
            )
        if not isinstance(feature_id, str) or not feature_id:
            feature_id = "unknown"
        if not isinstance(rule_id, str) or not rule_id:
            rule_id = "unknown"
        operation_ids = [item for item in operation_ids if isinstance(item, str) and item]
        for operation_id in operation_ids:
            claim = (rule_id, operation_id)
            claims[claim] = claims.get(claim, 0) + 1
        projected_bindings.append({
            "feature_id": feature_id,
            "rule_id": rule_id,
            "operation_ids": operation_ids,
            "acceptance_expectation_ids": acceptance_ids,
        })

    result: list[dict[str, Any]] = []
    for binding in projected_bindings:
        rule = parsed_rules.get(binding["rule_id"])
        raw_rule = raw_rules_by_id.get(binding["rule_id"], {})
        raw_operations = raw_rule.get("operations") if isinstance(raw_rule, Mapping) else None
        raw_operations_by_id = {
            item.get("operation_id"): item
            for item in raw_operations[:8]
            if isinstance(item, Mapping) and isinstance(item.get("operation_id"), str)
        } if isinstance(raw_operations, list) else {}
        parsed_operations = (
            {operation.operation_id: operation for operation in rule.operations}
            if rule is not None
            else {}
        )
        operation_rows = []
        shared = False
        for operation_id in binding["operation_ids"]:
            claim_is_shared = claims.get((binding["rule_id"], operation_id), 0) > 1
            shared |= claim_is_shared
            operation = parsed_operations.get(operation_id)
            raw_operation = raw_operations_by_id.get(operation_id, {})
            operation_rows.append({
                "operation_id": operation_id,
                "operation": operation.operation if operation else _bounded_text(raw_operation.get("operation"), 64),
                "details": operation.model_dump(mode="json", exclude_none=True) if operation else None,
                "shared_operation": claim_is_shared,
                "execution_evidence_status": "GAP" if claim_is_shared else "NOT_RUN",
            })
        conditions = [
            condition.model_dump(mode="json", exclude_none=True)
            for condition in rule.conditions
        ] if rule is not None else []
        result.append({
            **binding,
            "conditions": conditions,
            "operations": operation_rows,
            "shared_operation": shared,
            "execution_evidence_status": "GAP" if shared else "NOT_RUN",
            "execution_evidence_note": (
                "需要此 Feature 自己通过正向验收，并在不同场景留下可区分的实际事件轨迹。"
                if shared
                else "尚未执行对应机制场景。"
            ),
        })
    return result


def _safe_repair_capability_gaps(candidate: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Expose stable gap identifiers without echoing free-form model text."""

    program = candidate.get("mechanic_program")
    gaps = program.get("capability_gaps") if isinstance(program, Mapping) else None
    if not isinstance(gaps, list):
        return []
    return [
        {
            "gap_id": _bounded_text(gap.get("gap_id"), 64),
            "feature_id": _bounded_text(gap.get("feature_id"), 64),
            "field_path": _bounded_text(gap.get("field_path"), 128),
            "requires_human_input": gap.get("requires_human_input") if isinstance(gap.get("requires_human_input"), bool) else None,
        }
        for gap in gaps[:16]
        if isinstance(gap, Mapping)
    ]


def _feature_binding_repair_review(program: Any) -> list[dict[str, Any]]:
    """Describe each binding and its evidence gap without treating declarations as proof."""

    if program is None:
        return []
    rules_by_id = {rule.rule_id: rule for rule in program.rules}
    claim_counts: dict[tuple[str, str], int] = {}
    for binding in program.feature_bindings:
        for operation_id in binding.operation_ids:
            claim = (binding.rule_id, operation_id)
            claim_counts[claim] = claim_counts.get(claim, 0) + 1

    result: list[dict[str, Any]] = []
    for binding in program.feature_bindings:
        rule = rules_by_id.get(binding.rule_id)
        operations_by_id = (
            {operation.operation_id: operation for operation in rule.operations}
            if rule is not None
            else {}
        )
        operation_rows = []
        shared = False
        for operation_id in binding.operation_ids:
            operation = operations_by_id.get(operation_id)
            is_shared = claim_counts.get((binding.rule_id, operation_id), 0) > 1
            shared |= is_shared
            operation_rows.append({
                "operation_id": operation_id,
                "operation": operation.operation if operation else None,
                "details": operation.model_dump(mode="json", exclude_none=True) if operation else None,
                "shared_operation": is_shared,
                "execution_evidence_status": "GAP" if is_shared else "NOT_RUN",
            })
        result.append({
            "feature_id": binding.feature_id,
            "rule_id": binding.rule_id,
            "operation_ids": list(binding.operation_ids),
            "acceptance_expectation_ids": list(binding.acceptance_expectation_ids),
            "conditions": [
                item.model_dump(mode="json", exclude_none=True)
                for item in rule.conditions
            ] if rule else [],
            "operations": operation_rows,
            "shared_operation": shared,
            "execution_evidence_status": "GAP" if shared else "NOT_RUN",
            "execution_evidence_note": (
                "需要此 Feature 自己通过正向验收，并在不同场景留下可区分的实际事件轨迹。"
                if shared
                else "尚未执行对应机制场景。"
            ),
        })
    return result


def _validate_stage_b_repair_scope(
    base: Mapping[str, Any],
    candidate: Mapping[str, Any],
) -> None:
    """Permit only Support content and Feature bindings to change in a repair copy."""

    base_copy = copy.deepcopy(dict(base))
    candidate_copy = copy.deepcopy(dict(candidate))
    if candidate_copy.get("schema_version") != base_copy.get("schema_version"):
        raise _request_error("修复副本不能更改 Stage B Schema 版本。")

    base_skills = base_copy.get("skills")
    candidate_skills = candidate_copy.get("skills")
    if not isinstance(base_skills, Mapping) or not isinstance(candidate_skills, Mapping):
        raise _request_error("修复副本缺少技能对象。")
    if set(base_skills) != set(candidate_skills):
        raise _request_error("修复副本不能新增或删除技能槽。")
    base_support = base_skills.get("support")
    candidate_support = candidate_skills.get("support")
    if not isinstance(base_support, Mapping) or not isinstance(candidate_support, Mapping):
        raise _request_error("Support 修复内容必须是对象。")
    editable_support_fields = {
        "name",
        "description",
        "input_type",
        "trigger",
        "role_in_loop",
        "actions",
        "modes",
    }
    if base_support.get("status") != candidate_support.get("status"):
        raise _request_error("人工修复不能改变 Support 的正式设计状态。")
    if (
        set(base_support) - editable_support_fields
        != set(candidate_support) - editable_support_fields
        or {
            key: value for key, value in base_support.items()
            if key not in editable_support_fields
        }
        != {
            key: value for key, value in candidate_support.items()
            if key not in editable_support_fields
        }
    ):
        raise _request_error("修复工作区只能编辑 Support 的名称、描述、触发与动作内容。")

    base_program = base_copy.get("mechanic_program")
    candidate_program = candidate_copy.get("mechanic_program")
    if not isinstance(base_program, Mapping) or not isinstance(candidate_program, Mapping):
        raise _request_error("Feature 修复要求保留原有机制程序对象。")
    base_bindings = base_program.get("feature_bindings")
    candidate_bindings = candidate_program.get("feature_bindings")
    if not isinstance(base_bindings, list) or not isinstance(candidate_bindings, list):
        raise _request_error("Feature Binding 必须保持为列表。")
    base_feature_ids = [
        item.get("feature_id") if isinstance(item, Mapping) else None
        for item in base_bindings
    ]
    candidate_feature_ids = [
        item.get("feature_id") if isinstance(item, Mapping) else None
        for item in candidate_bindings
    ]
    if candidate_feature_ids != base_feature_ids:
        raise _request_error("修复不得删除、重命名或重排原始 Feature 义务。")

    base_copy["skills"]["support"] = "__human_repair_scope__"
    candidate_copy["skills"]["support"] = "__human_repair_scope__"
    base_copy["mechanic_program"]["feature_bindings"] = "__human_repair_scope__"
    candidate_copy["mechanic_program"]["feature_bindings"] = "__human_repair_scope__"
    if base_copy != candidate_copy:
        raise _request_error(
            "修复副本还修改了 Support 和 Feature Binding 以外的技能或机制内容。"
        )


def _json_diff(
    before: Any,
    after: Any,
    *,
    maximum_entries: int = 128,
) -> list[dict[str, Any]]:
    """Return bounded leaf-level differences for the local repair preview."""

    result: list[dict[str, Any]] = []

    def visit(previous: Any, current: Any, path: str) -> None:
        if len(result) >= maximum_entries:
            return
        if isinstance(previous, Mapping) and isinstance(current, Mapping):
            for key in sorted(set(previous) | set(current), key=str):
                child_path = f"{path}.{key}" if path else str(key)
                visit(previous.get(key), current.get(key), child_path)
                if len(result) >= maximum_entries:
                    return
            return
        if isinstance(previous, list) and isinstance(current, list):
            for index in range(max(len(previous), len(current))):
                previous_item = previous[index] if index < len(previous) else None
                current_item = current[index] if index < len(current) else None
                visit(previous_item, current_item, f"{path}[{index}]")
                if len(result) >= maximum_entries:
                    return
            return
        if previous != current:
            result.append({
                "field_path": path or "$",
                "before": _bounded_diff_value(previous),
                "after": _bounded_diff_value(current),
            })

    visit(before, after, "")
    return result


def _bounded_diff_value(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return value[:512]
    try:
        encoded = json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError):
        return "[non-JSON value]"
    return encoded[:512]


def _stage_b_field_repair_feedback(
    candidate: Mapping[str, Any],
    errors: list[Any],
    concept: CombatSkillKitConceptIRV1 | CombatSkillKitConceptIRV2,
) -> list[dict[str, Any]]:
    """Private repair context: actual values and bounded, rule-derived options.

    This projection is intentionally separate from safe API/SQLite diagnostics.
    It suggests compatible structures without inventing missing design content.
    """
    contract = stage_b_mechanic_contract(concept)
    feedback: list[dict[str, Any]] = []
    for error in errors[:16]:
        if not isinstance(error, Mapping) or not isinstance(error.get("field_path"), str):
            continue
        path = error["field_path"]
        parts = _parse_safe_field_path(path)
        value: Any = candidate
        parent: Any = candidate
        for part in parts:
            parent = value
            if isinstance(value, Mapping):
                # Pydantic inserts union discriminator labels in error paths;
                # they are schema branches, not nested JSON object keys.
                if part not in value and part in (value.get("kind"), value.get("lifecycle")):
                    continue
                value = value.get(part)
            elif isinstance(value, list) and isinstance(part, int) and 0 <= part < len(value):
                value = value[part]
            else:
                value = None
                break
        slot = parts[1] if len(parts) > 1 and parts[0] == "skills" else None
        kind = parent.get("kind") if isinstance(parent, Mapping) else None
        mode = "modes" in parts
        options = [
            row for row in contract["combinations"]
            if kind in row["kind"] and slot in row["slots"]
            and not (row["mode"] == "main" and mode)
            and not (row["mode"] == "required" and not mode)
        ]
        feedback.append({
            "field_path": path,
            "actual_value": _bounded_diff_value(value),
            "action_kind": kind,
            "rule_code": error.get("rule_code"),
            "violated_rule": error.get("validation_message", error.get("message")),
            "allowed_combinations": options,
            "fixed_resource_bindings": contract["resource_bindings"] if kind in {"resource_gain", "resource_spend"} else [],
            "preconditions": contract["invariants"][:3],
        })
    return feedback


def _stage_b_intent_field_repair_feedback(
    candidate: Mapping[str, Any],
    errors: list[Any],
    concept: CombatSkillKitConceptIRV1 | CombatSkillKitConceptIRV2,
) -> list[dict[str, Any]]:
    """Project compiler failures back onto the semantic Stage B response fields."""

    contract = stage_b_mechanic_intent_contract(concept)
    skills = candidate.get("skills") if isinstance(candidate.get("skills"), Mapping) else {}
    feedback: list[dict[str, Any]] = []
    for error in errors[:16]:
        if not isinstance(error, Mapping) or not isinstance(error.get("field_path"), str):
            continue
        path = error["field_path"]
        parts = _parse_safe_field_path(path)
        slot = parts[1] if len(parts) > 1 and parts[0] == "skills" and isinstance(parts[1], str) else None
        action: Mapping[str, Any] | None = None
        mode = False
        if slot in skills and isinstance(skills[slot], Mapping):
            node = skills[slot]
            if "modes" in parts:
                mode = True
                try:
                    mode_item = node["modes"][parts[parts.index("modes") + 1]]
                    action_item = mode_item["actions"][parts[parts.index("actions") + 1]]
                    action = action_item if isinstance(action_item, Mapping) else None
                except (KeyError, IndexError, TypeError):
                    action = None
            elif "actions" in parts:
                try:
                    action_item = node["actions"][parts[parts.index("actions") + 1]]
                    action = action_item if isinstance(action_item, Mapping) else None
                except (KeyError, IndexError, TypeError):
                    action = None
        kind = action.get("kind") if action is not None else None
        options = [
            row for row in contract["combinations"]
            if kind in row["kind"] and slot in row["slots"]
            and not (row["mode"] == "main" and mode)
            and not (row["mode"] == "required" and not mode)
        ]
        item: dict[str, Any] = {
            "field_path": path,
            "actual_value": _bounded_diff_value(_safe_value_at_path(candidate, parts)),
            "action_kind": kind,
            "rule_code": error.get("rule_code"),
            "violated_rule": error.get("validation_message", error.get("message")),
            "allowed_timing_combinations": options,
            "fixed_resource_bindings": contract["resource_bindings"] if kind in {"resource_gain", "resource_spend"} else [],
            "namespace_rule": "resource 对象只引用 Resource；state 和 condition_state 只引用 State。",
        }
        if error.get("rule_code") in {"RESOURCE_ID_USED_AS_STATE", "STATE_ID_USED_AS_RESOURCE", "MECHANIC_ID_NAMESPACE_COLLISION"}:
            item["reference_options"] = {
                "resources": [row["resource_id"] for row in contract["resource_bindings"]],
                "states": [state.get("state", {}).get("id") for state in candidate.get("states", []) if isinstance(state, Mapping) and isinstance(state.get("state"), Mapping)],
            }
        feedback.append(item)
    return feedback


def _safe_creative_ir_field_errors(
    error: CreativeIRValidationError,
    response_payload: Mapping[str, Any] | None,
) -> list[dict[str, str]]:
    if error.reason_code in {
        "STAGE_B_SKILL_SLOT_CONTRACT_INVALID",
        "CREATIVE_IR_REFERENCE_INVALID",
        "CONDITIONAL_DAMAGE_CONTRACT_INVALID",
        "CONDITIONAL_DAMAGE_PROGRAM_INVALID",
        "RUNTIME_GAP",
    } and error.details.get("issues"):
        slot_rules = {
            "CREATIVE_IR_REFERENCE_INVALID": ("CREATIVE_IR_REFERENCE_INVALID", "机制引用未满足已保存的核心玩法或机制程序约束。", "已声明且适用的引用"),
            "ACTION_EVENT_UNSUPPORTED": ("ACTION_EVENT_UNSUPPORTED", "动作类型、技能槽、模式与 machine_event 的组合没有对应消费者；按机制事件契约修复，不能以 null 伪造成功。", "mechanic_contract 中兼容且满足前置条件的组合"),
            "RESOURCE_REFERENCE_INVALID": ("RESOURCE_REFERENCE_INVALID", "资源动作必须引用核心玩法阶段已声明的资源。", "Stage A 资源 ID"),
            "UNKNOWN_RESOURCE": ("RESOURCE_REFERENCE_INVALID", "资源动作必须引用核心玩法阶段已声明的资源。", "Stage A 资源 ID"),
            "STATE_ID_USED_AS_RESOURCE": ("STATE_ID_USED_AS_RESOURCE", "该资源操作引用了 State ID；请提供已声明的 ResourceReference。", "Stage A Resource ID"),
            "RESOURCE_ID_USED_AS_STATE": ("RESOURCE_ID_USED_AS_STATE", "该状态操作引用了 Resource ID；请提供真实 StateReference 和状态创建路径。", "已声明且可执行的 State ID"),
            "MECHANIC_ID_NAMESPACE_COLLISION": ("MECHANIC_ID_NAMESPACE_COLLISION", "同一标识同时属于 Resource 与 State 命名空间，不能作为状态依赖使用。", "独立且唯一的 State ID"),
            "UNKNOWN_STATE": ("STATE_REFERENCE_INVALID", "状态动作必须引用已声明的 State；只写 State ID 不会自动创建状态。", "已声明的 State ID 与可执行创建来源"),
            "RESOURCE_DIRECTION_CONFLICT": ("RESOURCE_DIRECTION_CONFLICT", "Stage A/B 设计冲突：该技能槽的资源获得或消费违反已保存核心玩法绑定，不能自动改写 Stage A。", "Stage A gained_by_slots / spent_by_slots 允许的方向"),
            "STATE_REFERENCE_INVALID": ("STATE_REFERENCE_INVALID", "状态动作必须引用已声明状态，不能把资源 ID 当作状态 ID。", "states 中的状态 ID"),
            "STATE_CONSUMPTION_PRECONDITION_REQUIRED": ("STATE_CONSUMPTION_PRECONDITION_REQUIRED", "状态消费伤害缺少有效的前置状态引用。", "已声明的 condition_state_id"),
            "STATE_CREATION_PATH_REQUIRED": ("STATE_CREATION_PATH_REQUIRED", "状态条件没有真实可执行的创建动作；仅声明状态不足以满足前置条件。", "合法 state_apply 或通用机制状态创建动作"),
            "STATE_CREATION_ORDER_INVALID": ("STATE_CREATION_ORDER_INVALID", "状态在条件求值前尚不可用（创建可能晚于触发，或发生在同一 direct_hit 事件）。", "先前事件创建并保留的状态"),
            "STATE_CONSUMPTION_PATH_REQUIRED": ("STATE_CONSUMPTION_PATH_REQUIRED", "状态消费伤害在同一技能内没有 direct_hit 状态消费动作。", "同技能合法 state_consume + direct_hit"),
            "DAMAGE_STATE_CONDITION_EVENT_INVALID": ("DAMAGE_STATE_CONDITION_EVENT_INVALID", "该伤害事件不读取 condition_state_id，不能静默忽略状态条件。", "可实际消费状态的伤害结构"),
            "STATE_LIFECYCLE_TRIGGER_CONFLICT": ("STATE_LIFECYCLE_TRIGGER_CONFLICT", "Runtime 会在条件伤害求值前清除该状态；请采用能覆盖触发时机的生命周期，不能忽略状态条件。", "在 direct_hit 前仍有效的状态"),
            "STATE_LIFECYCLE_BINDING_CONFLICT": ("STATE_LIFECYCLE_BINDING_CONFLICT", "状态声明生命周期与真实创建路径不一致。", "与实际创建动作一致的状态生命周期"),
            "STATE_BINDING_CONFLICT": ("STATE_BINDING_CONFLICT", "状态在不同创建路径上的持有者范围或生命周期冲突。", "单一且可执行的状态绑定"),
            "RUNTIME_GAP": ("RUNTIME_GAP", "当前 Runtime 事件或目标无法忠实表达这项条件伤害；原草稿未修改。", "受支持的 direct_hit、State 条件与技能来源组合"),
            "MECHANIC_PROGRAM_ID_CONFLICT": ("MECHANIC_PROGRAM_ID_CONFLICT", "机制程序中的稳定标识已用于不同内容，无法安全合并。", "唯一且一致的机制标识"),
            "FIELD_TYPE_OBJECT": (
                "FIELD_TYPE_OBJECT",
                "技能槽必须是对象。",
                "对象",
            ),
            "SKILL_SLOT_REQUIRED": (
                "SKILL_SLOT_REQUIRED",
                "缺少必备技能槽。",
                "完整技能对象",
            ),
            "REQUIRED_SKILL_UNRESOLVED": (
                "REQUIRED_SKILL_UNRESOLVED",
                "五个必备技能槽都必须标记为 DEFINED。",
                "DEFINED",
            ),
            "OPTIONAL_R_DECISION_REQUIRED": (
                "OPTIONAL_R_DECISION_REQUIRED",
                "R 必须明确标记为 DEFINED 或 NO_SKILL。",
                "DEFINED 或 NO_SKILL",
            ),
            "SKILL_SLOT_ALIAS_CONFLICT": (
                "SKILL_SLOT_ALIAS_CONFLICT",
                "普通攻击同时使用了别名和规范键，无法安全选择其中一项。",
                "仅使用 basic_attack",
            ),
            "SKILL_SLOT_UNKNOWN": (
                "SKILL_SLOT_UNKNOWN",
                "技能对象包含当前契约未定义的槽键。",
                "规范技能槽键",
            ),
        }
        results: list[dict[str, str]] = []
        issues = error.details.get("issues", [])
        if not isinstance(issues, list):
            issues = []
        for issue in issues[:16]:
            if not isinstance(issue, Mapping):
                continue
            path = issue.get("field_path")
            source_rule = issue.get("rule_code")
            if not isinstance(path, str) or not isinstance(source_rule, str):
                continue
            rule_code, message, expected_type = slot_rules.get(
                source_rule,
                ("SKILL_SLOT_CONTRACT_INVALID", "技能槽结构未满足当前阶段契约。", "合法技能槽对象"),
            )
            results.append({
                "field_path": path[:256],
                "error_type": "stage_b_slot_validation_error",
                "rule_code": rule_code,
                "validation_rule_id": rule_code,
                "message": message,
                "validation_message": message,
                "expected_type": expected_type,
                "actual_type": str(issue.get("actual_type", _json_type_at_path(response_payload, _parse_safe_field_path(path))))[:40],
                "expected": expected_type,
                "repair_guidance": _repair_guidance_for(rule_code, "stage_b_slot_validation_error"),
                "repairability": "NOT_ASSESSED",
                "automatic_repair": "NOT_ATTEMPTED",
            })
        return results

    rules = {
        "NUMERIC_GROWTH_CURVE_REQUIRED": (
            "STANDARD_GROWTH_CURVE_UNAVAILABLE",
            "没有标准成长曲线；这些伤害目标需要明确分配自定义曲线。",
        ),
        "NUMERIC_GROWTH_TARGET_INVALID": (
            "GROWTH_TARGET_REFERENCE_INVALID",
            "成长曲线引用了未知目标、非伤害目标或重复目标。",
        ),
        "NUMERIC_IR_TARGET_INVALID": (
            "NUMERIC_TARGET_SET_INVALID",
            "数值目标集合缺项或包含未声明目标。",
        ),
        "NUMERIC_IR_INTEGER_REQUIRED": (
            "NUMERIC_INTEGER_REQUIRED",
            "充能次数必须是整数。",
        ),
    }
    rule_code, message = rules.get(
        error.reason_code,
        (error.reason_code, "结构化数值规则未通过严格校验。"),
    )
    missing = set(error.details.get("missing_growth_targets", []))
    results: list[dict[str, str]] = []
    for path in error.field_paths[:32]:
        if path == "growth_curve_overrides" and missing:
            expected_type = "每个伤害目标都必须有成长曲线"
            actual_type = "缺少目标绑定"
        elif path.startswith("values."):
            expected_type = "有限数值"
            actual_type = _json_type_at_path(response_payload, _parse_safe_field_path(path))
        elif ".target_ids[" in path:
            expected_type = "已声明的伤害数值目标 ID"
            actual_type = _json_type_at_path(response_payload, _parse_safe_field_path(path))
        else:
            expected_type = "与 Numeric IR V2 契约一致的字段"
            actual_type = _json_type_at_path(response_payload, _parse_safe_field_path(path))
        results.append({
            "field_path": path[:256],
            "error_type": "domain_validation_error",
            "rule_code": rule_code,
            "message": message,
            "validation_message": message,
            "expected_type": expected_type,
            "actual_type": actual_type,
            "expected": expected_type,
            "repair_guidance": _repair_guidance_for(rule_code, "domain_validation_error"),
            "repairability": "MANUAL_REVIEW_REQUIRED",
            "automatic_repair": "NOT_ATTEMPTED",
        })
    return results


def _expected_json_type(error_type: str, location: tuple[Any, ...]) -> str:
    if error_type == "missing":
        return "必填字段"
    if error_type in {"decimal_parsing", "decimal_type", "float_type", "int_type"}:
        return "有限数值" if "factor" in location or "value" in location else "数值"
    if error_type in {"list_type", "tuple_type"}:
        return "数组"
    if error_type in {"dict_type", "model_type"}:
        return "对象"
    if error_type in {"string_type", "str_type"}:
        return "文本"
    if error_type == "literal_error":
        return "允许的枚举值"
    return "符合字段约束的值"


def _safe_allowed_values(error_type: str, context: Any) -> list[str]:
    """Expose enum choices only when Pydantic identifies a literal mismatch."""

    if error_type != "literal_error" or not isinstance(context, Mapping):
        return []
    expected = context.get("expected")
    if not isinstance(expected, str):
        return []
    values = re.findall(r"'([A-Za-z0-9_.:-]{1,64})'", expected)
    return list(dict.fromkeys(values))[:32]


def _repair_guidance_for(rule_code: str, error_type: str) -> str:
    guidance = {
        "FIELD_REQUIRED": "提供缺失的必需字段，并保留其他有效内容。",
        "FIELD_NOT_ALLOWED": "将有效语义放入契约允许的字段后移除非法字段，不要丢弃机制。",
        "FIELD_TYPE_NUMBER": "提供有限的 JSON 数值，不要用文本或空值替代。",
        "FIELD_TYPE_ARRAY": "按契约返回数组，并保留数组内所有合法条目。",
        "FIELD_TYPE_OBJECT": "按契约返回对象，并补齐其中必需结构。",
        "ENUM_VALUE_INVALID": "从 allowed_values 中选择准确的机器可读枚举值。",
        "ACTION_MAGNITUDE_UNIT_REQUIRED": "为伤害、治疗或护盾动作补充匹配的数值单位。",
        "ACTION_REFERENCE_REQUIRED": "引用已声明的资源或状态 ID；不得新造未声明引用。",
        "SUPPORT_ACTION_REQUIRED": "为已声明的 Support 设计真实触发动作或模式，不要使用空模板。",
        "REQUIRED_SKILL_UNRESOLVED": "完成未定义的必需技能槽，并提供真实动作或模式，不得保留空白模板。",
        "SKILL_SLOTS_INCOMPLETE": "补齐缺失的必需技能槽和明确的 R 决策，保留已有技能机制。",
        "SUPPORT_SWITCH_INPUT_REQUIRED": "使用合法支援切入作为 Support 输入，不要用普通换人或反应替代。",
        "SHARED_OPERATION_EXPECTATION_IDS_REQUIRED": "为每个共享操作的 Feature 提供自己的验收预期 ID；不得伪造执行轨迹。",
        "SHARED_OPERATION_EXPECTATION_IDS_NOT_DISTINCT": "为共享操作的每个 Feature 使用不同验收预期 ID；不得删除真实 Feature。",
        "NUMERIC_TARGET_SET_INVALID": "只填写已声明的数值目标，补齐缺失目标，不得新增目标 ID。",
        "GROWTH_TARGET_REFERENCE_INVALID": "只引用已声明且适用的成长目标，并避免重复分配。",
        "STAGE_RESPONSE_SCHEMA_INVALID": "根据字段路径和契约规则修复结构，再提交完整阶段对象。",
        "SKILL_SLOT_REQUIRED": "只补齐字段路径指向的必备技能槽，并保留其他已通过内容。",
        "OPTIONAL_R_DECISION_REQUIRED": "在 skills.r.status 明确选择 DEFINED 或 NO_SKILL；不得省略 R 决策。",
        "SKILL_SLOT_ALIAS_CONFLICT": "只保留规范的 skills.basic_attack 键，并核对冲突内容，不要丢弃技能设计。",
        "SKILL_SLOT_UNKNOWN": "只使用 basic_attack、passive、e、q、support、r 六个规范技能槽键。",
        "STAGE_B_SKILL_SLOT_CONTRACT_INVALID": "按字段路径修复 Stage B 槽位，不要重做已成功的核心玩法阶段。",
    }
    if rule_code in guidance:
        return guidance[rule_code]
    if error_type in {"missing", "extra_forbidden"}:
        return "按当前阶段契约补齐或修正字段；不得通过删除有效机制规避校验。"
    return "按预期类型和校验说明修复该字段，保留已通过校验的设计。"


def _authoring_numeric_error_code(error: Exception) -> str:
    """Map local numeric proposal failures to stable safe diagnostics."""
    if isinstance(error, _AuthoringNumericProposalError):
        return error.reason_code
    message = str(error)
    if message.startswith("numeric reference repair"):
        return "NUMERIC_REFERENCE_REPAIR_SCOPE_INVALID"
    if isinstance(error, ModelTimeoutError):
        return "PROVIDER_TIMEOUT"
    if "numeric authoring IDs must identify" in message:
        return "AUTHORING_NUMERIC_ID_SCOPE_INVALID"
    if "numeric response escaped" in message:
        return "AUTHORING_NUMERIC_TARGET_SCOPE_INVALID"
    if "growth anchors" in message or "growth curve" in message:
        return "AUTHORING_NUMERIC_CURVE_INVALID"
    if isinstance(error, ValidationError):
        return "AUTHORING_NUMERIC_SCHEMA_INVALID"
    return "AUTHORING_NUMERIC_PROPOSAL_INVALID"


def _authoring_numeric_user_message(error: Exception, reason_code: str) -> str:
    """Return concise Chinese feedback without exposing raw model output."""

    if isinstance(error, _AuthoringNumericProposalError):
        return error.user_message
    return {
        "PROVIDER_TIMEOUT": "Provider 请求超时；没有可展示的数值提案，调用结果可能未知。草稿保持不变。",
        "NUMERIC_REFERENCE_REPAIR_SCOPE_INVALID": "引用纠错试图改写原数值、单位、成长或有效引用；提案未应用，原草稿保持不变。",
        "AUTHORING_NUMERIC_ID_SCOPE_INVALID": "AI 返回了无法关联到当前技能、状态或资源的参数；数值提案未应用，草稿保持不变。",
        "AUTHORING_NUMERIC_TARGET_SCOPE_INVALID": "AI 返回内容超出了本次单项数值范围；数值提案未应用，草稿保持不变。",
        "AUTHORING_NUMERIC_CURVE_INVALID": "AI 数值或等级成长不合法；数值提案未应用，草稿保持不变。",
        "AUTHORING_NUMERIC_SCHEMA_INVALID": "AI 返回的数值结构缺字段或类型不正确；数值提案未应用，草稿保持不变。",
        "AUTHORING_NUMERIC_PROPOSAL_INVALID": "AI 数值提案未通过结构或机制校验；数值提案未应用，草稿保持不变。",
    }.get(reason_code, "数值提案处理失败；草稿保持不变。")


def _json_type_at_path(value: Any, location: tuple[Any, ...]) -> str:
    current = value
    for part in location:
        if isinstance(current, Mapping) and isinstance(part, str):
            if part not in current:
                return "missing"
            current = current[part]
        elif isinstance(current, list) and isinstance(part, int) and 0 <= part < len(current):
            current = current[part]
        else:
            return "missing"
    if current is None:
        return "null"
    if isinstance(current, bool):
        return "boolean"
    if isinstance(current, Mapping):
        return "object"
    if isinstance(current, list):
        return "array"
    if isinstance(current, (int, float)):
        return "number"
    if isinstance(current, str):
        return "string"
    return "unknown"


def _parse_safe_field_path(path: str) -> tuple[Any, ...]:
    parts: list[Any] = []
    for segment in re.finditer(r"([^.[\]]+)|\[(\d+)\]", path):
        name, index = segment.groups()
        parts.append(int(index) if index is not None else name)
    return tuple(parts)


def _prepare_authoring_draft_mechanic_state(
    current: CombatAuthoringDraftV1,
    proposed: CombatAuthoringDraftV1,
    request: Mapping[str, Any],
    *,
    reviewed_skill_slot: str | None = None,
) -> CombatAuthoringDraftV1:
    """Preserve server-owned typed evidence and make free-text edits explicit.

    A plain draft save can edit readable content, but it cannot author or forge
    typed mechanism attestations. Confirmed wording-only edits rebind the same
    typed object; unconfirmed trigger/action edits remain saveable but stale.
    """
    server_owned_fields = (
        "typed_states",
        "typed_states_binding_fingerprint",
        "typed_mechanic_program",
        "typed_mechanic_source_fingerprint",
        "approved_mechanic_decisions",
    )
    if reviewed_skill_slot is None and any(getattr(proposed, field) != getattr(current, field) for field in server_owned_fields):
        raise ValueError("结构化状态、通用机制程序和已审核规则只能由对应的审核操作更新。")

    confirmed_slots = request.get("confirm_mechanic_text_slots", [])
    if not isinstance(confirmed_slots, list) or any(
        not isinstance(slot, str) or slot not in ALL_SKILL_SLOTS for slot in confirmed_slots
    ):
        raise ValueError("措辞确认的技能槽列表不正确。")
    if len(confirmed_slots) != len(set(confirmed_slots)):
        raise ValueError("措辞确认的技能槽不能重复。")
    if reviewed_skill_slot in confirmed_slots:
        raise ValueError("接受 AI 技能提案与保留旧机制的措辞确认不能同时用于同一技能。")

    confirm_states = request.get("confirm_states_as_wording") is True
    confirm_constellations = request.get("confirm_constellation_text_ids", [])
    if not isinstance(confirm_constellations, list) or any(
        not isinstance(identifier, str) or identifier not in {f"C{i}" for i in range(1, 7)}
        for identifier in confirm_constellations
    ):
        raise ValueError("措辞确认的命座 ID 列表不正确。")
    if len(confirm_constellations) != len(set(confirm_constellations)):
        raise ValueError("措辞确认的命座 ID 不能重复。")

    skills = dict(proposed.skills)
    for slot, previous in current.skills.items():
        candidate = skills.get(slot)
        if candidate is None:
            if previous.typed_mechanic is not None:
                raise ValueError(f"不能通过普通文本保存删除 {slot} 的 Typed 机制；请使用该技能的审核操作。")
            continue
        if slot != reviewed_skill_slot and candidate.typed_mechanic != previous.typed_mechanic:
            raise ValueError(f"不能通过普通草稿保存伪造或替换 {slot} 的 Typed 机制。")
        if slot != reviewed_skill_slot and candidate.required_numeric_fields != previous.required_numeric_fields:
            raise ValueError(f"{slot} 的数值作用点声明属于结构化机制；请使用审核操作修改。")

        if slot != reviewed_skill_slot:
            candidate = candidate.model_copy(update={
                "mechanic_binding_fingerprint": previous.mechanic_binding_fingerprint,
            })
        projection_changed = candidate.trigger != previous.trigger or candidate.actions != previous.actions
        if slot in confirmed_slots:
            if not projection_changed:
                raise ValueError(f"{slot} 没有触发条件或动作文字变化，无需确认措辞。")
            if previous.typed_mechanic is None:
                raise ValueError(f"{slot} 没有可保留的 Typed 机制，不能确认文字与机制一致。")
            candidate = bind_authoring_skill_mechanic(candidate, previous.typed_mechanic)
        skills[slot] = candidate
    unknown_confirmed_slots = set(confirmed_slots) - set(current.skills)
    if unknown_confirmed_slots:
        raise ValueError("措辞确认只能用于草稿中已有且具有 Typed 机制的技能。")
    proposed.skills = skills

    if proposed.states != current.states and reviewed_skill_slot is None:
        proposed.typed_states_binding_fingerprint = current.typed_states_binding_fingerprint
        if confirm_states:
            if current.typed_states is None:
                raise ValueError("当前状态没有可靠的 Typed State 来源，不能确认只是措辞变化。")
            proposed = bind_authoring_typed_states(proposed, current.typed_states)
    elif confirm_states and reviewed_skill_slot is None:
        raise ValueError("状态文本没有变化，无需确认措辞。")

    previous_constellations = {
        item.id: item for item in current.numeric.constellations
    } if current.numeric else {}
    candidate_numeric = proposed.numeric
    if candidate_numeric is not None:
        confirmed_ids = set(confirm_constellations)
        updated_constellations = []
        for item in candidate_numeric.constellations:
            previous = previous_constellations.get(item.id)
            if previous is None:
                fingerprint = constellation_mechanic_binding_fingerprint(item)
            else:
                structured_fields = (
                    "q_mode_overrides",
                    "target_reassignment_on_invalidation",
                    "axis_followup",
                    "mechanic_modifiers",
                )
                structured_changed = any(
                    getattr(item, field) != getattr(previous, field) for field in structured_fields
                )
                effect_changed = item.effect != previous.effect
                if structured_changed:
                    fingerprint = constellation_mechanic_binding_fingerprint(item)
                elif item.id in confirmed_ids:
                    if not effect_changed or constellation_mechanic_status(previous) != "CURRENT":
                        raise ValueError(f"{item.id} 没有可确认的既有结构化机制或效果文本变化。")
                    fingerprint = constellation_mechanic_binding_fingerprint(item)
                else:
                    fingerprint = previous.mechanic_binding_fingerprint
            updated_constellations.append(item.model_copy(update={"mechanic_binding_fingerprint": fingerprint}))
        unknown_confirmed_ids = confirmed_ids - set(previous_constellations)
        if unknown_confirmed_ids:
            raise ValueError("措辞确认只能用于草稿中已有的命座。")
        proposed.numeric = candidate_numeric.model_copy(update={"constellations": updated_constellations})

    if current.typed_mechanic_program is not None and reviewed_skill_slot is None:
        typed_sources_unchanged = (
            all(
                proposed.skills.get(slot) is not None
                and proposed.skills[slot].typed_mechanic == skill.typed_mechanic
                for slot, skill in current.skills.items()
            )
            and proposed.typed_states == current.typed_states
        )
        skills_are_current = all(
            authoring_skill_mechanic_status(skill) == "CURRENT"
            for skill in proposed.skills.values()
            if skill.typed_mechanic is not None
        )
        states_are_current = (
            proposed.typed_states is None
            or authoring_states_binding_fingerprint(proposed) == proposed.typed_states_binding_fingerprint
        )
        if typed_sources_unchanged and skills_are_current and states_are_current:
            proposed = bind_authoring_mechanic_program(proposed, current.typed_mechanic_program)
        else:
            proposed.typed_mechanic_source_fingerprint = current.typed_mechanic_source_fingerprint

    return CombatAuthoringDraftV1.model_validate(proposed.model_dump(mode="json"))


def _bind_authoring_stage_b_snapshot(
    draft: CombatAuthoringDraftV1,
    mechanics: CombatSkillKitMechanicIRV2,
) -> CombatAuthoringDraftV1:
    """Attach only Stage B structures whose readable projection still matches."""
    for slot, mechanic in mechanics.skills.items():
        if slot == "r":
            draft.r_status = mechanic.status
        if mechanic.status != "DEFINED":
            continue
        readable = draft.skills.get(slot)
        projected = extract_authoring_draft(
            {"skills": {slot: mechanic.model_dump(mode="json")}}, draft.run_id
        ).skills.get(slot)
        if readable is None or projected is None:
            continue
        if readable.trigger != projected.trigger or readable.actions != projected.actions:
            continue
        draft.skills[slot] = bind_authoring_skill_mechanic(readable, mechanic)

    projected_states = extract_authoring_draft(
        {"states": [state.model_dump(mode="json") for state in mechanics.states]}, draft.run_id
    ).states
    states_match = draft.states == projected_states
    if states_match:
        draft = bind_authoring_typed_states(draft, list(mechanics.states))

    skills_match = all(
        mechanic.status != "DEFINED"
        or (
            slot in draft.skills
            and authoring_skill_mechanic_status(draft.skills[slot]) == "CURRENT"
        )
        for slot, mechanic in mechanics.skills.items()
    )
    if skills_match and states_match:
        draft = bind_authoring_mechanic_program(draft, mechanics.mechanic_program)
    return draft


def _apply_accepted_skill_proposal_structure(
    current: CombatAuthoringDraftV1,
    proposed: CombatAuthoringDraftV1,
    audits: list[Any],
    current_revision: int,
) -> tuple[CombatAuthoringDraftV1, str | None]:
    """Persist a reviewed AI skill's typed artifacts alongside its accepted text."""
    matches = []
    for audit in audits:
        if not isinstance(audit, Mapping):
            continue
        if (
            audit.get("stage") != "authoring_skill"
            or audit.get("attempt_state") != "COMPLETED"
            or audit.get("outcome") != "SUCCEEDED"
            or audit.get("proposal_applied")
            or audit.get("proposal_rejected")
        ):
            continue
        slot = audit.get("target_slot")
        before_payload = audit.get("proposal_payload")
        after_skill = proposed.skills.get(slot) if isinstance(slot, str) else None
        if not isinstance(before_payload, Mapping) or after_skill is None:
            continue
        if all(
            before_payload.get(field) == getattr(after_skill, field)
            for field in ("name", "description", "trigger", "actions", "required_numeric_fields")
        ):
            matches.append(audit)
    if not matches:
        return proposed, None
    if len(matches) > 1:
        matches.sort(key=lambda item: str(item.get("finished_at") or item.get("attempt_id") or ""))
    audit = matches[-1]
    if audit.get("expected_revision") != current_revision:
        raise ValueError("技能提案绑定的草稿修订已变化；请重新生成提案。")

    proposal_ir = audit.get("proposal_ir")
    slot = audit.get("target_slot")
    if not isinstance(proposal_ir, Mapping) or not isinstance(slot, str):
        raise ValueError("技能提案缺少已验证的 Typed IR；草稿文本未写入。")
    try:
        typed_skill = SkillMechanicIRV2.model_validate(proposal_ir.get("skill"))
    except ValidationError as error:
        raise ValueError("技能提案的 Typed IR 无法恢复；草稿文本未写入。") from error
    if typed_skill.status != "DEFINED":
        raise ValueError("待接受技能提案不是完整 DEFINED 机制；草稿未更新。")
    # INVARIANT: only the exact persisted, same-revision proposal can authorize
    # typed replacement. A matching readable preview cannot launder unrelated
    # client edits to State/Program/decision evidence through ordinary PUT.
    for field in (
        "typed_states", "typed_states_binding_fingerprint", "typed_mechanic_program",
        "typed_mechanic_source_fingerprint", "approved_mechanic_decisions",
    ):
        if getattr(proposed, field) != getattr(current, field):
            raise ValueError("接受技能提案不能同时替换其他结构化机制或审核规则。")
    previous = current.skills.get(slot)
    submitted_typed = proposed.skills[slot].typed_mechanic
    allowed_typed = [typed_skill, previous.typed_mechanic if previous else None]
    if audit["proposal_payload"].get("typed_mechanic") is None:
        allowed_typed.append(None)  # Historical previews omitted the binding.
    if submitted_typed not in allowed_typed:
        raise ValueError("提交的 Typed 机制与已审核技能提案不一致；草稿未更新。")
    proposed.skills[slot] = bind_authoring_skill_mechanic(proposed.skills[slot], typed_skill)

    raw_state_definitions = audit.get("proposal_state_definitions", [])
    if raw_state_definitions:
        try:
            typed_additions = [TypeAdapter(StateMechanicIRV2).validate_python(item) for item in raw_state_definitions]
        except ValidationError as error:
            raise ValueError("技能提案的 Typed State 无法恢复；草稿文本未写入。") from error
        existing_states = current.typed_states
        existing_states_current = (
            existing_states is not None
            and authoring_states_binding_fingerprint(current) == current.typed_states_binding_fingerprint
        )
        if existing_states_current or not current.states:
            merged_states = {state.state_id: state for state in existing_states or []}
            merged_states.update({state.state_id: state for state in typed_additions})
            proposed.typed_states = list(merged_states.values())
            state_projection = extract_authoring_draft(
                {"states": [state.model_dump(mode="json") for state in typed_additions]}, current.run_id
            ).states
            existing_state_ids = {
                state.state_id for state in existing_states or []
            }
            proposed.states = [*current.states, *[
                text for state, text in zip(typed_additions, state_projection)
                if state.state_id not in existing_state_ids
            ]]
            proposed = bind_authoring_typed_states(proposed, proposed.typed_states)

    raw_program = audit.get("proposal_mechanic_program")
    if isinstance(raw_program, Mapping):
        try:
            program = MechanicProgramProposalV1.model_validate(raw_program)
        except ValidationError as error:
            raise ValueError("技能提案的通用机制程序无法恢复；草稿文本未写入。") from error
        every_readable_skill_is_typed = all(
            not skill.actions
            or (
                skill.typed_mechanic is not None
                and authoring_skill_mechanic_status(skill) == "CURRENT"
            )
            for skill in proposed.skills.values()
        )
        states_are_typed = (
            proposed.typed_states is not None
            and authoring_states_binding_fingerprint(proposed) == proposed.typed_states_binding_fingerprint
        ) or not proposed.states
        if every_readable_skill_is_typed and states_are_typed:
            proposed = bind_authoring_mechanic_program(proposed, program)
    return proposed, slot


def _bind_reviewed_decision_to_typed_sources(
    before: CombatAuthoringDraftV1,
    after: CombatAuthoringDraftV1,
    candidate: Mapping[str, Any],
) -> CombatAuthoringDraftV1:
    """Bind exact reviewed text changes to the same Typed Skill or leave a gap.

    The recipe's structured rules are persisted separately in the same draft.
    A Resource/State namespace correction is performed only when the reviewed
    formula names a resource and the old typed action points to that exact ID.
    """
    action_fields = [
        item for item in candidate.get("fields", [])
        if isinstance(item, Mapping)
        and isinstance(item.get("path"), list)
        and len(item["path"]) == 4
        and item["path"][0] == "skills"
        and item["path"][2] == "actions"
        and isinstance(item["path"][3], int)
    ]
    rules = [item for item in candidate.get("rules", []) if isinstance(item, Mapping)]
    source_concept = None
    try:
        if after.core_concept:
            source_concept = concept_ir_from_payload(dict(after.core_concept))
    except (ValidationError, CreativeIRValidationError, TypeError):
        source_concept = None
    resource_ids = {item.resource_id for item in source_concept.resources} if source_concept else set()
    changed_slots: set[str] = set()
    typed_structure_changed = False

    for item in action_fields:
        _, slot, _, text_index = item["path"]
        old_skill = before.skills.get(slot)
        new_skill = after.skills.get(slot)
        if old_skill is None or new_skill is None or old_skill.typed_mechanic is None:
            continue
        if authoring_skill_mechanic_status(old_skill) != "CURRENT":
            continue
        projected = extract_authoring_draft(
            {"skills": {slot: old_skill.typed_mechanic.model_dump(mode="json")}}, before.run_id
        ).skills.get(slot)
        if projected is None or text_index >= len(projected.actions):
            continue
        if projected.actions[text_index] != item.get("before"):
            continue
        if text_index >= len(old_skill.typed_mechanic.actions):
            # A decision recipe may only rewrite a main action represented at
            # the exact projected position; mode headers are not action slots.
            continue

        action = old_skill.typed_mechanic.actions[text_index]
        source_path = item["path"]
        for rule in rules:
            source_paths = rule.get("source_paths", [])
            applies_to_cost = (
                rule.get("kind") == "linear_per_resource"
                and source_path in source_paths
                and isinstance(rule.get("resource_id"), str)
            )
            if (
                applies_to_cost
                and action.kind == "state_consume"
                and action.reference_id == rule["resource_id"]
                and rule["resource_id"] in resource_ids
                and rule["resource_id"] not in {state.state_id for state in before.typed_states or []}
            ):
                action_payload = action.model_dump(mode="json")
                action_payload.pop("state_operation", None)
                action_payload.update({
                    "kind": "resource_spend",
                    "reference_id": rule["resource_id"],
                    "machine_event": "direct_hit",
                })
                action = ResourceSpendActionIRV2.model_validate(action_payload)
                typed_structure_changed = True
                break

        if text_index < len(new_skill.actions) and new_skill.actions[text_index] == item.get("after"):
            actions = list(new_skill.typed_mechanic.actions)
            actions[text_index] = action
            mechanic = SkillMechanicIRV2.model_validate({
                **new_skill.typed_mechanic.model_dump(mode="json"),
                "actions": [item.model_dump(mode="json") for item in actions],
            })
            after.skills[slot] = bind_authoring_skill_mechanic(new_skill, mechanic)
            changed_slots.add(slot)

    if after.typed_mechanic_program is not None and not typed_structure_changed:
        all_current = all(
            authoring_skill_mechanic_status(skill) == "CURRENT"
            for skill in after.skills.values()
            if skill.typed_mechanic is not None
        )
        states_current = (
            after.typed_states is None
            or authoring_states_binding_fingerprint(after) == after.typed_states_binding_fingerprint
        )
        if all_current and states_current:
            after = bind_authoring_mechanic_program(after, after.typed_mechanic_program)
    return after


def _request_error(message: str) -> WebApplicationError:
    return WebApplicationError("COMBAT_DESIGN_REQUEST_INVALID", message, status_code=422, stage="combat_request", retryable=False)


def _conflict_error(message: str) -> WebApplicationError:
    return WebApplicationError("COMBAT_SKILLKIT_CONFLICT", message, status_code=409, stage="combat_persistence", retryable=False)


def _world_error(error: CombatWorldError) -> WebApplicationError:
    message = str(error)
    status_code = 409 if "变化" in message else 422
    return WebApplicationError("COMBAT_WORLD_RESOURCE_ERROR", message, status_code=status_code, stage="combat_world", retryable=False)

