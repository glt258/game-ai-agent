"""Prepare a bounded, source-bound request for Combat SkillKit generation.

This boundary validates the user request, reads the selected combat profile,
filters private context, snapshots the current Authoring Draft, and binds any
explicit bridge scope. It does not create a Run, call a Provider, or mutate a
Draft.
"""

from __future__ import annotations

import copy
import hashlib
import json
import re
from collections.abc import Callable, Mapping
from typing import Any, Protocol

from pydantic import ValidationError

from character_intelligence.combat_skillkit_creative_ir import (
    CombatSkillKitConceptIRV2,
    CreativeIRValidationError,
    concept_ir_from_payload,
)
from character_intelligence.combat_skillkit_v2 import ALL_SKILL_SLOTS, CombatSkillKitV2

from ..errors import WebApplicationError
from .character_profile_documents import LocalCharacterProfileGuide, profile_text_relevance
from .combat_world import CombatWorldError

_SAFE_CHARACTER_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,99}$")
_MAX_BRIEF_CHARACTERS = 12_000
_MAX_COMPACT_CONTEXT_BYTES = 16_000
_MAX_COMPACT_CONTEXT_SECTION_BYTES = 3_000
_CONTEXT_BUDGET_METADATA_KEY = "_combat_designer_context_budget"
_PROFILE_CONTEXT_METADATA_KEY = "_combat_designer_profile_version"
_PRIVATE_PROFILE_DOCUMENT_KEY = "_combat_designer_private_profile_document"
_CURRENT_AUTHORING_DRAFT_SNAPSHOT_KEY = "_combat_designer_current_authoring_draft"
_AUTHORING_BRIDGE_SCOPE_KEY = "_combat_designer_legacy_v6_bridge"
_AUTHORING_BRIDGE_SCHEMA_VERSION = "legacy_to_v6_authoring_bridge/1.0"
_V6_UNIFIED_GENERATION_CONTRACT = "combat_designer_v6_unified"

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


class CombatWorldReader(Protocol):
    """The read-only world data required to prepare one generation request."""

    def get_character(self, character_id: str) -> Any: ...


class CombatGenerationRequestPreparer:
    """Build the immutable input snapshot consumed by a Generation Run."""

    def __init__(
        self,
        *,
        world: CombatWorldReader,
        read_private_profile_document: Callable[[str], Mapping[str, Any]],
        load_authoring_draft_snapshot: Callable[..., dict[str, Any] | None],
        validate_kit: Callable[[Any], CombatSkillKitV2],
        conflict_error: Callable[[str], BaseException],
        world_error: Callable[[CombatWorldError], BaseException],
    ) -> None:
        self._world = world
        self._read_private_profile_document = read_private_profile_document
        self._load_authoring_draft_snapshot = load_authoring_draft_snapshot
        self._validate_kit = validate_kit
        self._conflict_error = conflict_error
        self._world_error = world_error

    def prepare(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """Validate the request and assemble its bounded source snapshot."""

        character_id = payload.get("character_id")
        brief = payload.get("brief")
        scope = payload.get("scope")
        workflow_mode = payload.get("workflow_mode", "legacy_full")
        generation_contract = payload.get("generation_contract")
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
        if generation_contract is not None and generation_contract != _V6_UNIFIED_GENERATION_CONTRACT:
            raise _request_error("生成契约版本不正确。")
        if generation_contract == _V6_UNIFIED_GENERATION_CONTRACT and workflow_mode != "product_workbench_vnext":
            raise _request_error("V6 统一生成契约必须运行在现有 VNext 创作工作台中。")

        bridge_request = payload.get("authoring_bridge")
        bridge_slots: list[str] | None = None
        if bridge_request is not None:
            if (
                generation_contract != _V6_UNIFIED_GENERATION_CONTRACT
                or workflow_mode != "product_workbench_vnext"
            ):
                raise _request_error("历史草稿补全必须使用 V6 统一工作流。")
            if not isinstance(bridge_request, Mapping):
                raise _request_error("authoring_bridge 必须是明确的技能范围对象。")
            raw_bridge_slots = bridge_request.get("allowed_skill_slots")
            if (
                not isinstance(raw_bridge_slots, list)
                or not raw_bridge_slots
                or any(not isinstance(item, str) for item in raw_bridge_slots)
                or len(raw_bridge_slots) != len(set(raw_bridge_slots))
                or set(raw_bridge_slots) - set(ALL_SKILL_SLOTS)
            ):
                raise _request_error("历史草稿补全必须明确选择不重复且受支持的技能范围。")
            bridge_slots = list(raw_bridge_slots)

        try:
            world_character = self._world.get_character(character_id)
            current_kit = world_character.kit
            character_context = copy.deepcopy(world_character.context)
            source_fingerprint = world_character.source_fingerprint
            display_name = world_character.display_name
        except CombatWorldError as error:
            supplied_kit = payload.get("current_kit")
            if not isinstance(supplied_kit, Mapping):
                raise self._world_error(error) from error
            parsed_kit = self._validate_kit(supplied_kit)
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

        growth_curve_reader = getattr(self._world, "standard_skill_growth_curve", None)
        if callable(growth_curve_reader):
            try:
                growth_curve = growth_curve_reader(
                    None if character_id.startswith("combat_candidate_") else character_id
                )
            except CombatWorldError as error:
                raise self._world_error(error) from error
            if growth_curve is not None:
                current_kit = copy.deepcopy(dict(current_kit))
                current_kit["_numeric_growth_curve_snapshot"] = growth_curve

        compact_context = _compact_character_context(character_context)
        # A fresh full candidate is isolated until acceptance. Reuse, experiments and
        # scoped bridges must still match the saved Brief of their source.
        fresh_full_candidate = (
            generation_contract == _V6_UNIFIED_GENERATION_CONTRACT
            and payload.get("generation_mode") is None
            and bridge_request is None
            and payload.get("reuse_core_from_run_id") is None
            and payload.get("stop_after_stage") is None
            and payload.get("stage_b_model_experiment") is None
            and payload.get("comparison_run_id") is None
        )
        authoring_draft_snapshot = self._load_authoring_draft_snapshot(
            payload,
            character_id=character_id,
            brief=brief.strip(),
            allow_unsaved_brief=payload.get("generation_mode") == "design_first" or fresh_full_candidate,
        )
        if authoring_draft_snapshot is not None:
            if fresh_full_candidate and authoring_draft_snapshot["source_fingerprint"] != source_fingerprint:
                raise self._conflict_error("当前角色来源已变化，请重新载入草稿后生成完整技能组。")
            compact_context[_CURRENT_AUTHORING_DRAFT_SNAPSHOT_KEY] = authoring_draft_snapshot

        if bridge_slots is not None:
            if authoring_draft_snapshot is None:
                raise _request_error("历史草稿补全必须绑定当前 Authoring Draft；没有创建生成任务。")
            saved_core = authoring_draft_snapshot["content"].get("core_concept")
            if saved_core is not None:
                try:
                    parsed_core = concept_ir_from_payload(saved_core)
                except (CreativeIRValidationError, ValidationError, TypeError, ValueError):
                    raise self._conflict_error(
                        "历史 Draft 的 Stage A 概念无法验证；没有创建生成任务，也没有覆盖原设计。"
                    ) from None
                if not isinstance(parsed_core, CombatSkillKitConceptIRV2):
                    raise self._conflict_error(
                        "历史 Draft 的 Stage A 概念不是 V6 支持的结构；没有创建生成任务。"
                    )
            compact_context[_AUTHORING_BRIDGE_SCOPE_KEY] = {
                "schema_version": _AUTHORING_BRIDGE_SCHEMA_VERSION,
                "allowed_skill_slots": bridge_slots,
                "draft_id": authoring_draft_snapshot["draft_id"],
                "revision": authoring_draft_snapshot["revision"],
                "numeric_target_catalog_digest": authoring_draft_snapshot["numeric_target_coverage"]["catalog_digest"],
                "source_content_fingerprint": _content_sha256({
                    "content": authoring_draft_snapshot["content"],
                    "numeric_values": authoring_draft_snapshot["numeric_values"],
                    "numeric_target_catalog_digest": authoring_draft_snapshot["numeric_target_coverage"]["catalog_digest"],
                }),
            }

        return {
            "character_id": character_id,
            "display_name": display_name,
            "brief": brief.strip(),
            "current_kit": current_kit,
            "character_context": compact_context,
            "source_fingerprint": source_fingerprint,
            "workflow_mode": workflow_mode,
            "generation_contract": generation_contract,
        }


def _request_error(message: str) -> WebApplicationError:
    """Keep input rejection consistent across the Combat request boundary."""

    return WebApplicationError(
        "COMBAT_DESIGN_REQUEST_INVALID",
        message,
        status_code=422,
        stage="combat_request",
        retryable=False,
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
    """Prefer evidenced personality-bearing passages in a bounded long field."""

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
    """Preserve the run-snapshot contract with bounded profile fields."""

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
    """Version the selected role's allowlisted facts independently of its roster."""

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


def _content_sha256(value: Any) -> str:
    """Hash canonical JSON to bind source and Draft revisions."""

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
