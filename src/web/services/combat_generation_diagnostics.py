"""Pure diagnostic projections for Combat SkillKit generation failures.

These helpers translate persisted failure codes and validated field paths into
stable, safe explanations. They do not load or mutate runs, drafts, providers,
or persistence state.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

_GENERATION_FAILURE_STAGE_LABELS = {
    "core_concept": "核心玩法构思（Stage A）",
    "skill_mechanics": "完整技能机制生成（Stage B）",
    "initial_numeric_design": "技能初始数值设计",
    "numeric_constellations": "数值校准与命座（Stage C）",
    "compile": "确定性编译",
    "mechanism_validation": "机制校验",
    "human_review": "人工审核",
}

_GENERATION_FAILURE_RULE_MESSAGES = {
    "FIELD_NOT_ALLOWED": "模型输出了当前阶段契约未定义的字段；需要保留有效语义并移除不支持的字段。",
    "FREE_ACTIVATION_CONFLICT": "技能被设置为免费释放，但同时声明了冷却、充能或激活资源消耗。",
    "ACTION_EVENT_UNSUPPORTED": "该动作、技能槽、模式与触发时机的组合没有当前契约支持的执行路径。",
    "STATE_CONSUMPTION_PRECONDITION_REQUIRED": "状态消耗伤害缺少已声明且可触发的状态前置引用。",
    "RESOURCE_DIRECTION_CONFLICT": "技能的资源获取或消耗方向与 Stage A 已确认的资源绑定冲突。",
    "UNKNOWN_STATE": "状态动作引用了未声明的状态，或没有可验证的创建来源。",
    "MECHANIC_ID_NAMESPACE_COLLISION": "State ID 与 Stage A Resource ID 重名；即使 namespace 不同，也必须为 State 使用独立 ID。",
    "STATE_CREATION_PATH_REQUIRED": "该 State 已被条件效果读取，但没有受支持且先于触发事件的结构化创建来源；文字说明不算创建动作。",
    "VALID_CONTENT_CHANGED": "自动修复改动了未授权字段或其他设计内容；为保护原设计，该修复结果已拒绝。",
    "CONSTELLATION_REQUIRED": "命座提案缺少当前阶段要求的命座内容。",
}

_GENERATION_PROVIDER_FAILURE_MESSAGES = {
    "PROVIDER_TIMEOUT": "模型服务响应超时；本次没有得到可用的阶段结果。",
    "PROVIDER_RATE_LIMITED": "模型服务触发限流；本次没有得到可用的阶段结果。",
    "PROVIDER_UNAVAILABLE": "模型服务暂不可用；本次没有得到可用的阶段结果。",
    "PROVIDER_NETWORK_FAILURE": "无法确认模型服务是否收到完整请求；本次没有得到可用的阶段结果。",
    "PROVIDER_AUTHENTICATION_FAILED": "模型服务认证失败；本次没有得到可用的阶段结果。",
    "PROVIDER_CONTEXT_LIMIT": "请求超过模型服务的上下文限制；本次没有得到可用的阶段结果。",
    "PROVIDER_REFUSAL": "模型服务拒绝了本次请求；本次没有得到可用的阶段结果。",
    "PROVIDER_CONFIGURATION_INVALID": "当前模型配置无法完成本次请求。",
    "PROVIDER_REQUEST_FAILED": "模型服务请求失败；详细上游信息未对浏览器公开。",
    "OUTPUT_TRUNCATED": "模型响应达到输出长度上限，完整阶段结构未返回。",
}

_GENERATION_SAFE_FIELD_PATH = re.compile(r"^[A-Za-z0-9_.\[\]-]{1,240}$")
_GENERATION_SKILL_FIELD = re.compile(r"^skills\.(basic_attack|passive|e|q|support|r)(.*)$")
_GENERATION_MODE_INDEX = re.compile(r"\.modes\[(\d+)\]")
_GENERATION_ACTION_INDEX = re.compile(r"\.actions\[(\d+)\]")
_GENERATION_SKILL_LABELS = {
    "basic_attack": "普通攻击",
    "passive": "被动",
    "e": "E 技能",
    "q": "Q 技能",
    "support": "Support 技能",
    "r": "R 技能",
}


def _generation_failure_stage_label(stage: Any) -> str:
    """Return a fixed display label without exposing unknown stage text."""

    if isinstance(stage, str):
        return _GENERATION_FAILURE_STAGE_LABELS.get(stage, "生成阶段")
    return "生成阶段"


def _generation_failure_field_label(field_path: str) -> str:
    """Convert a validated field path into a readable combat-design label."""

    match = _GENERATION_SKILL_FIELD.match(field_path)
    if match is not None:
        skill_slot, suffix = match.groups()
        label = _GENERATION_SKILL_LABELS[skill_slot]
        mode_match = _GENERATION_MODE_INDEX.search(suffix)
        action_match = _GENERATION_ACTION_INDEX.search(suffix)
        if mode_match is not None:
            label += f" · 模式 {int(mode_match.group(1)) + 1}"
        if action_match is not None:
            label += f" · 第 {int(action_match.group(1)) + 1} 个动作"
        if "activation_cost_mode" in suffix or field_path == "skills.support":
            label += " · 释放契约"
        elif "timing_intent" in suffix:
            label += " · 触发时机"
        elif "condition_state" in suffix:
            label += " · 状态前置"
        elif "resource_gain" in suffix:
            label += " · Resource 获取"
        elif "resource_spend" in suffix:
            label += " · Resource 消耗"
        elif "state_apply" in suffix:
            label += " · State 施加"
        elif "state_consume" in suffix:
            label += " · State 消耗"
        elif action_match is None and mode_match is None:
            label += " · 技能机制"
        else:
            label += " · 动作字段"
        return label
    if field_path.startswith("constellations."):
        return "对应命座机制"
    if field_path.startswith("mechanic_program."):
        return "结构化机制规则"
    if field_path.startswith(("values.", "numeric_targets.", "growth_anchors")):
        return "技能数值目标"
    if field_path.startswith("states."):
        return "状态定义"
    return "当前阶段结构字段"


def _generation_failure_issues(values: Any, *, source: str) -> list[dict[str, Any]]:
    """Project only bounded, validated field diagnostics for a user response."""

    if not isinstance(values, list):
        return []
    issues: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for item in values[:16]:
        if not isinstance(item, Mapping):
            continue
        field_path = item.get("field_path")
        if not isinstance(field_path, str) or not _GENERATION_SAFE_FIELD_PATH.fullmatch(field_path):
            continue
        rule_code = item.get("rule_code")
        rule_code = rule_code if isinstance(rule_code, str) and re.fullmatch(
            r"[A-Z][A-Z0-9_]{1,95}", rule_code
        ) else "UNKNOWN_FIELD_RULE"
        identity = (source, field_path, rule_code)
        if identity in seen:
            continue
        seen.add(identity)
        issues.append({
            "source": source,
            "field_path": field_path,
            "label": _generation_failure_field_label(field_path),
            "rule_code": rule_code,
            "error_type": (
                item.get("error_type")[:96]
                if isinstance(item.get("error_type"), str)
                else "UNKNOWN"
            ),
            "reason": _GENERATION_FAILURE_RULE_MESSAGES.get(
                rule_code,
                "该字段未通过当前阶段的严格结构或机制校验。",
            ),
            "expected_type": (
                item.get("expected_type")[:160]
                if isinstance(item.get("expected_type"), str)
                else None
            ),
            "actual_type": (
                item.get("actual_type")[:160]
                if isinstance(item.get("actual_type"), str)
                else None
            ),
        })
    return issues


def _generation_failure_category(
    error: Mapping[str, Any],
    details: Mapping[str, Any],
    *,
    stage: str,
    field_errors: list[dict[str, Any]],
) -> str:
    """Classify persisted failure evidence without using provider response text."""

    code = error.get("code") if isinstance(error.get("code"), str) else ""
    reason_code = error.get("reason_code") if isinstance(error.get("reason_code"), str) else ""
    failure_category = details.get("failure_category")
    provider_status = details.get("provider_http_status")

    if code in {"COMBAT_SKILLKIT_DRAFT_REVISION_CONFLICT", "COMBAT_V6_CANDIDATE_CAS_CONFLICT"} or "CAS" in code:
        return "CAS_CONFLICT"
    if code in {"COMBAT_SKILLKIT_DATABASE_WRITE_FAILED", "PERSISTENCE_WRITE_FAILED"} or "DATABASE_WRITE" in reason_code:
        return "DATABASE_WRITE_FAILED"
    if reason_code == "PROVIDER_REQUEST_FAILED" and isinstance(provider_status, int):
        return "PROVIDER_HTTP_ERROR"
    if reason_code in _GENERATION_PROVIDER_FAILURE_MESSAGES:
        return reason_code
    if reason_code == "OUTPUT_TRUNCATED" or failure_category == "response_truncated":
        return "OUTPUT_TRUNCATED"
    if failure_category == "provider":
        return "PROVIDER_HTTP_ERROR" if isinstance(provider_status, int) else "PROVIDER_ERROR"
    if stage == "numeric_constellations":
        return "NUMERIC_CALIBRATION_FAILED"
    rule_codes = {item["rule_code"] for item in field_errors}
    if rule_codes.intersection({
        "FREE_ACTIVATION_CONFLICT",
        "ACTION_EVENT_UNSUPPORTED",
        "STATE_CONSUMPTION_PRECONDITION_REQUIRED",
        "RESOURCE_DIRECTION_CONFLICT",
        "UNKNOWN_STATE",
        "MECHANIC_ID_NAMESPACE_COLLISION",
        "STATE_CREATION_PATH_REQUIRED",
    }):
        return "MECHANISM_CONTRACT_INVALID"
    if (
        reason_code == "STAGE_RESPONSE_SCHEMA_INVALID"
        or failure_category in {"schema_validation", "response_contract", "response_truncated", "provider_response"}
    ):
        return "OUTPUT_SCHEMA_INVALID"
    if code.startswith("COMBAT_CANON") or stage == "canon":
        return "CANON_VALIDATION_FAILED"
    if stage in {"skill_mechanics", "initial_numeric_design", "numeric_constellations"}:
        return "DESIGN_STAGE_FAILED"
    return "UNKNOWN"
