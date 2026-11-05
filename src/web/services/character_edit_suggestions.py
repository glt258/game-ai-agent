"""Generate and validate patch-only suggestions for an existing Canon character."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from pydantic import ValidationError

from agents.errors import (
    ModelAuthenticationError,
    ModelError,
    ModelMalformedResponseError,
    ModelOutputTruncatedError,
    ModelRateLimitError,
    ModelTimeoutError,
    ModelUnavailableError,
)
from agents.model_protocol import AgentModel
from agents.models import AgentPrompt, ModelTurn, NpcCharacterView, NpcRuntimeView
from character_intelligence.naming_design import NamingIntent, naming_candidate_diagnostics, naming_generation_guidance
from character_intelligence.character_edit_proposal_v1 import (
    CHARACTER_EDIT_PROPOSAL_V1,
    CharacterEditProposalV1,
)

from ..errors import WebApplicationError, model_invocations_from_error
from ..schemas.characters import CharacterEditProposalHistoryDTO

LOGGER = logging.getLogger(__name__)

EDIT_FIELD_PATHS = {
    "name": "name.display_name",
    "occupation": "basic_profile.occupation",
    "design_pitch": "character_hook.first_impression",
    "personality": "personality.surface_traits",
    "story_hook": "narrative.story_entry_points",
    "ability_concept": "ability.rule",
    "weapon_design": "weapon_design",
}
EDIT_PROPOSAL_ONLY_FIELDS = frozenset(
    {"background", "relationship_ideas", "knowledge_scope"}
)
EDIT_SOURCE_PATHS = {
    **EDIT_FIELD_PATHS,
    "background": "narrative.personal_conflict",
    "relationship_ideas": "life.social_connections",
    "knowledge_scope": "agent_profile.default_information_behavior",
    "weapon_design": "weapon_design",
}
EDIT_FIELDS = frozenset((*EDIT_FIELD_PATHS, *EDIT_PROPOSAL_ONLY_FIELDS))
_MAX_EDIT_CONTEXT_CHARS = 24_000
_EDIT_OUTPUT_TOKENS_BASE = 1200
_EDIT_OUTPUT_TOKENS_PER_FIELD = 300
_FENCED_JSON = re.compile(r"\A```(?:json)?\s*(.*?)\s*```\Z", re.IGNORECASE | re.DOTALL)


def selected_character_values(profile: Mapping[str, Any], fields: Sequence[str]) -> dict[str, Any]:
    """Project only the selected character facts into the model request."""

    return {
        field: _read_mapping_path(profile, EDIT_SOURCE_PATHS[field])
        for field in fields
    }


def generate_existing_edit_suggestion(
    model: AgentModel,
    *,
    target_character_id: str,
    target_name: str,
    current_values: Mapping[str, Any],
    accepted_changes: Mapping[str, Any],
    request: str,
    selected_fields: Sequence[str],
    naming_intent: str = "REDESIGN",
    rejected_names: Sequence[str] = (),
    naming_context: Mapping[str, Any] | None = None,
) -> CharacterEditProposalHistoryDTO:
    """Call one bounded model turn and map its validated patch to review history."""

    payload = {
        "target": {
            "character_id": target_character_id,
            "display_name": target_name,
        },
        "request": request,
        "selected_fields": list(selected_fields),
        "current_values": dict(current_values),
        "already_accepted_values": dict(accepted_changes),
    }
    original_name = accepted_changes.get("name.display_name") or current_values.get("name") or target_name
    if "name" in selected_fields:
        payload["naming"] = {
            "intent": naming_intent,
            "polish_reference_name" if naming_intent == "POLISH" else "comparison_only_not_style_example": original_name,
            "user_rejected_names": list(rejected_names)[-30:],
            "omitted_rejection_count": max(0, len(rejected_names) - 30),
            "creative_context": dict(naming_context or {}),
            "instructions": naming_generation_guidance(NamingIntent(naming_intent)),
            "output": "name_candidates 返回 3–5 个 {name, rationale, direction}，name 变更取首个合格候选；只供审核，不自动接受。",
        }
    if len(json.dumps(payload, ensure_ascii=False, separators=(",", ":"))) > _MAX_EDIT_CONTEXT_CHARS:
        raise _failure("context_too_large", tuple(selected_fields))

    prompt = AgentPrompt(
        system_contract=(
            "You propose a local edit to an existing character. Return only one JSON object "
            "that satisfies the supplied character_edit_proposal_v1 schema. Propose patches "
            "only for selected_fields and only when the request supports a meaningful change. "
            "Only propose a name change when name is explicitly selected. Do not create a character, output IDs, add approval state, rewrite the "
            "whole profile, or modify any unselected field. Keep relationship_ideas as prose "
            "without inventing target IDs. If the request does not support a meaningful value, "
            "do not fabricate one. For weapon_design, return all eight editable design fields "
            "without design_status. If the user asks for a redesign, the current weapon is "
            "replaceable: do not preserve its name, form, category or combat pattern unless the "
            "request asks to keep them. Keep confirmed character facts and explicit constraints. "
            "Never derive a weapon family from occupation, invent numeric balance, or add new "
            "world rules."
        ),
        character=NpcCharacterView(
            character_id=target_character_id,
            display_name=target_name,
            occupation="",
            surface_traits=(),
            values=(),
            knowledge_style="",
            speech_style="",
            communication_habits=(),
            default_information_behavior="",
            public_address="",
        ),
        runtime=NpcRuntimeView(
            story_id="character_edit",
            story_title="Existing character edit proposal",
            participation_role=None,
            active_case_ids=(),
            active_incident_ids=(),
        ),
        messages=(),
        available_tools=(),
        session_id=f"character_edit_{uuid4().hex}",
        turn_number=1,
        response_format=CHARACTER_EDIT_PROPOSAL_V1,
        authoring_payload=payload,
        invocation_purpose="existing_character_edit",
        # Scale the bounded output cap only with fields the user authorized.
        max_output_tokens=(
            _EDIT_OUTPUT_TOKENS_BASE
            + _EDIT_OUTPUT_TOKENS_PER_FIELD * len(selected_fields)
        ),
    )

    try:
        turn = model.generate(prompt)
    except ModelOutputTruncatedError as error:
        raise _failure("truncated", tuple(selected_fields), error) from None
    except ModelMalformedResponseError as error:
        repaired_document = _parse_model_json(error.private_raw_response)
        if repaired_document is None:
            category = "json_parse" if error.reason_code == "INVALID_JSON" else "schema_mismatch"
            raise _failure(category, (), error) from None
        document = repaired_document
    except ModelError as error:
        raise _failure("provider_failure", (), error) from None
    except Exception as error:
        raise _failure("processing_failure", (), error) from None
    else:
        if not isinstance(turn, ModelTurn):
            raise _failure("schema_mismatch", ("root",))
        if turn.finish_reason == "length":
            raise _failure(
                "truncated",
                tuple(selected_fields),
                finish_reason=turn.finish_reason,
            )
        document = _document_from_turn(turn)

    if document.get("changes") == []:
        raise _failure("missing_content", tuple(selected_fields))
    try:
        proposal = CharacterEditProposalV1.model_validate(document)
    except ValidationError as error:
        raise _failure(
            "schema_mismatch",
            _safe_validation_paths(error, document),
        ) from None

    out_of_scope = tuple(
        change.field
        for change in proposal.changes
        if change.field not in selected_fields
    )
    if out_of_scope:
        raise _failure("out_of_scope_fields", out_of_scope)

    if proposal.name_candidates and "name" not in selected_fields:
        raise _failure("out_of_scope_fields", ("name",))
    if "name" in selected_fields:
        candidates = [item.model_dump() for item in proposal.name_candidates]
        if not candidates:
            # Read old one-value responses faithfully; do not invent alternatives.
            candidates = [{"name": change.value, "rationale": "", "direction": ""}
                          for change in proposal.changes if change.field == "name"]
        valid, warnings = [], []
        for candidate in candidates:
            issues = naming_candidate_diagnostics(
                candidate["name"], intent=NamingIntent(naming_intent), original_name=str(original_name),
                rejected_names=rejected_names, other_names=[item["name"] for item in valid],
            )
            if any(item["severity"] == "HARD_ERROR" for item in issues):
                continue
            warnings.extend(item["message"] for item in issues)
            valid.append(candidate)
        if not valid:
            raise _failure("naming_hard_error", ("name",))
        history = _map_proposal_to_history(proposal, request, selected_fields)
        history.suggested_changes["name.display_name"] = valid[0]["name"]
        history.field_decisions["name.display_name"] = "PENDING"
        history.naming_intent = naming_intent
        history.original_name = str(original_name)
        history.name_candidates = valid
        history.naming_warnings = warnings + (["有效名称不足三个，可主动重新生成获取更多构思。"] if len(valid) < 3 else [])
        return history

    try:
        return _map_proposal_to_history(proposal, request, selected_fields)
    except Exception as error:
        raise _failure("mapping_failure", tuple(selected_fields), error) from None


def _document_from_turn(turn: ModelTurn) -> Mapping[str, Any]:
    output = turn.structured_output
    if isinstance(output, Mapping):
        return dict(output)
    if isinstance(output, str):
        parsed = _parse_model_json(output)
        if parsed is not None:
            return parsed
        raise _failure("json_parse")
    if isinstance(turn.text, str):
        parsed = _parse_model_json(turn.text)
        if parsed is not None:
            return parsed
        raise _failure("json_parse")
    raise _failure("schema_mismatch", ("root",))


def _parse_model_json(raw: str | None) -> Mapping[str, Any] | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    text = raw.strip()
    fenced = _FENCED_JSON.fullmatch(text)
    if fenced is not None:
        text = fenced.group(1).strip()
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        return None
    return dict(value) if isinstance(value, Mapping) else None


def _safe_validation_paths(
    error: ValidationError,
    document: Mapping[str, Any],
) -> tuple[str, ...]:
    allowed = EDIT_FIELDS
    safe_paths: list[str] = []
    changes = document.get("changes")
    for issue in error.errors(include_url=False):
        location = issue.get("loc", ())
        if location and location[0] == "changes" and len(location) > 1:
            index = location[1]
            raw_change = changes[index] if isinstance(changes, list) and isinstance(index, int) and index < len(changes) else None
            field = raw_change.get("field") if isinstance(raw_change, Mapping) else None
            safe_paths.append(field if field in allowed else f"changes[{index}]")
        else:
            safe_paths.append("root")
    return tuple(dict.fromkeys(safe_paths))


def _map_proposal_to_history(
    proposal: CharacterEditProposalV1,
    request: str,
    selected_fields: Sequence[str],
) -> CharacterEditProposalHistoryDTO:
    suggested_changes: dict[str, Any] = {}
    proposal_only_changes: dict[str, Any] = {}
    field_decisions: dict[str, str] = {}
    for change in proposal.changes:
        if change.field in EDIT_FIELD_PATHS:
            destination = EDIT_FIELD_PATHS[change.field]
            value: Any = change.value
            if hasattr(value, "model_dump"):
                value = value.model_dump(mode="json")
            if change.field == "story_hook":
                value = [change.value]
            suggested_changes[destination] = value
            field_decisions[destination] = "PENDING"
        elif change.field in EDIT_PROPOSAL_ONLY_FIELDS:
            proposal_only_changes[change.field] = change.value
            field_decisions[change.field] = "PENDING"
        else:
            raise ValueError("Validated edit field has no proposal destination")

    if not field_decisions:
        raise ValueError("Validated edit response has no mappable fields")
    return CharacterEditProposalHistoryDTO(
        proposal_id=uuid4().hex,
        request=request.strip(),
        scope=list(selected_fields),
        suggested_changes=suggested_changes,
        proposal_only_changes=proposal_only_changes,
        field_decisions=field_decisions,
        decision="PENDING",
        created_at=datetime.now(timezone.utc).isoformat(),
    )


def _read_mapping_path(source: Mapping[str, Any], path: str) -> Any:
    value: Any = source
    for segment in path.split("."):
        if not isinstance(value, Mapping) or segment not in value:
            return None
        value = value[segment]
    return value


def _failure(
    category: str,
    field_paths: Sequence[str] = (),
    original_error: BaseException | None = None,
    *,
    finish_reason: str | None = None,
) -> WebApplicationError:
    safe_fields = tuple(
        dict.fromkeys(
            field if field in EDIT_FIELDS or field in EDIT_FIELD_PATHS.values() or field == "root"
            else "changes"
            for field in field_paths
        )
    )
    audits = model_invocations_from_error(original_error) if original_error is not None else ()
    details: dict[str, Any] = {
        "failure_category": category,
        "field_paths": list(safe_fields),
        "response_contract": CHARACTER_EDIT_PROPOSAL_V1,
    }
    if audits:
        latest = audits[-1]
        if latest.finish_reason is not None:
            details["finish_reason"] = latest.finish_reason
        if latest.usage is not None and latest.usage.output_tokens is not None:
            details["output_tokens"] = latest.usage.output_tokens
    elif finish_reason in {"stop", "tool_calls", "length", "content_filter", "null"}:
        details["finish_reason"] = finish_reason

    retryable = isinstance(original_error, (ModelRateLimitError, ModelTimeoutError, ModelUnavailableError))
    if isinstance(original_error, ModelAuthenticationError):
        retryable = False
    status_code = 502
    if isinstance(original_error, ModelRateLimitError):
        status_code = 503
    elif isinstance(original_error, ModelTimeoutError):
        status_code = 504

    LOGGER.warning(
        "character_edit_suggestion_failed category=%s field_paths=%s",
        category,
        ",".join(safe_fields) or "none",
    )
    code = {
        "provider_failure": "CHARACTER_EDIT_PROVIDER_FAILED",
        "truncated": "CHARACTER_EDIT_OUTPUT_TRUNCATED",
        "out_of_scope_fields": "CHARACTER_EDIT_FIELD_OUT_OF_SCOPE",
        "mapping_failure": "CHARACTER_EDIT_PROPOSAL_MAPPING_FAILED",
        "context_too_large": "CHARACTER_EDIT_CONTEXT_TOO_LARGE",
    }.get(category, "CHARACTER_EDIT_RESPONSE_INVALID")
    return WebApplicationError(
        code,
        _failure_message(category),
        status_code=status_code,
        stage="existing_character_edit",
        retryable=retryable,
        details=details,
        model_invocations=audits,
    )


def _failure_message(category: str) -> str:
    return {
        "provider_failure": "AI 服务调用失败，请稍后重试或检查服务配置。",
        "truncated": "AI 输出未完成，可能超过长度限制。请减少修改范围后重试。",
        "json_parse": "AI 返回内容格式不符合要求。",
        "schema_mismatch": "AI 返回内容格式不符合要求。",
        "missing_content": "AI 没有提供足够的修改内容，请补充修改要求后重试。",
        "naming_hard_error": "AI 名称候选重复原名、机械改写或重用了已拒绝的名称；草稿未修改，请重新构思。",
        "out_of_scope_fields": "修改建议包含无法应用的字段。",
        "mapping_failure": "AI 返回的数据无法转换为角色修改提案。",
        "processing_failure": "AI 修改提案处理失败，当前草稿未变化。",
        "context_too_large": "所选字段内容过长，请减少修改范围后重试。",
    }[category]


__all__ = [
    "EDIT_FIELD_PATHS",
    "EDIT_FIELDS",
    "EDIT_PROPOSAL_ONLY_FIELDS",
    "generate_existing_edit_suggestion",
    "selected_character_values",
]
