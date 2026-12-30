from __future__ import annotations

import json
from collections import deque
from typing import Any

import pytest

from agents import (
    LiveLLMAdapter,
    ProviderClientError,
    ProviderCompletion,
)
from web.errors import WebApplicationError
from web.services import character_edit_suggestions as edit_suggestions


class FakeProvider:
    """Return controlled DeepSeek-shaped completions without network access."""

    def __init__(self, completions: list[ProviderCompletion | BaseException]) -> None:
        self.completions = deque(completions)
        self.requests: list[dict[str, Any]] = []

    def complete(self, **request: Any) -> ProviderCompletion:
        self.requests.append(request)
        result = self.completions.popleft()
        if isinstance(result, BaseException):
            raise result
        return result


def _response(changes: list[dict[str, Any]]) -> str:
    return json.dumps(
        {"schema_version": "character_edit_proposal_v1", "changes": changes},
        ensure_ascii=False,
    )


def _generate(completion: ProviderCompletion, selected_fields: tuple[str, ...]):
    provider = FakeProvider([completion])
    model = LiveLLMAdapter(
        provider,
        provider="deepseek",
        model="deepseek-flash",
        max_retries=0,
    )
    result = edit_suggestions.generate_existing_edit_suggestion(
        model,
        target_character_id="char_test_001",
        target_name="Synthetic Character",
        current_values={"personality": ["谨慎"], "story_hook": ["社区巡查"]},
        accepted_changes={},
        request="让人物更善于倾听。",
        selected_fields=selected_fields,
    )
    return result, provider


def test_fake_provider_json_contract_and_patch_mapping_are_edit_specific() -> None:
    result, provider = _generate(
        ProviderCompletion(
            text=_response([{"field": "story_hook", "value": "社区公告栏的失窃线索"}])
        ),
        ("story_hook",),
    )

    assert result.suggested_changes == {
        "narrative.story_entry_points": ["社区公告栏的失窃线索"]
    }
    assert result.field_decisions == {"narrative.story_entry_points": "PENDING"}
    assert provider.requests[0]["response_contract"]["name"] == "character_edit_proposal_v1"
    assert provider.requests[0]["response_contract"]["mode"] == "json_object"
    assert provider.requests[0]["max_output_tokens"] == 1500
    system_message = provider.requests[0]["messages"][0]["content"]
    assert "character_edit_proposal_v1" in system_message
    assert "character_naming" not in system_message


def test_non_name_edit_accepts_explicit_empty_optional_name_candidates():
    """Optional naming output must not force names into an unrelated profile patch."""
    document = json.loads(_response([{"field": "personality", "value": ["谨慎", "善于倾听"]}]))
    document["name_candidates"] = []
    history, _ = _generate(ProviderCompletion(text=json.dumps(document)), ("personality",))
    assert history.suggested_changes == {"personality.surface_traits": ["谨慎", "善于倾听"]}
    assert history.name_candidates == []


def test_fake_provider_can_replace_the_existing_weapon_with_a_complete_field_patch() -> None:
    weapon = {
        "name": "不速之客",
        "form": "一只能够改变体型的异常生命。",
        "category": "角色绑定的异常生命",
        "operation": "与角色协同近身移动和连续扑击。",
        "combat_expression": "异常生命抛起敌人后由角色接续攻击。",
        "special_properties": "短暂伸展巨大的爪子与尾巴。",
        "character_connection": "顽皮而可靠，呼应角色俏皮亲切的性格。",
        "limitations": "不生成额外世界规则或技能数值。",
    }
    result, provider = _generate(
        ProviderCompletion(text=_response([{"field": "weapon_design", "value": weapon}])),
        ("weapon_design",),
    )

    assert result.suggested_changes == {"weapon_design": weapon}
    assert result.field_decisions == {"weapon_design": "PENDING"}
    assert "design_status" not in result.suggested_changes["weapon_design"]
    assert "the current weapon is replaceable" in provider.requests[0]["messages"][0]["content"]


def test_lightweight_json_fence_repair_uses_raw_response_only_in_memory() -> None:
    fenced = "```json\n" + _response([{"field": "personality", "value": ["更善于倾听"]}]) + "\n```"
    result, _ = _generate(ProviderCompletion(text=fenced), ("personality",))

    assert result.suggested_changes == {
        "personality.surface_traits": ["更善于倾听"]
    }


def test_fake_provider_invalid_json_reports_parse_category_without_echoing_response(caplog) -> None:
    raw = "private-model-content-is-not-for-logs"
    provider = FakeProvider([ProviderCompletion(text=raw)])
    model = LiveLLMAdapter(provider, provider="deepseek", model="deepseek-flash", max_retries=0)

    with pytest.raises(WebApplicationError) as captured:
        edit_suggestions.generate_existing_edit_suggestion(
            model,
            target_character_id="char_test_001",
            target_name="Synthetic Character",
            current_values={"personality": ["谨慎"]},
            accepted_changes={},
            request="调整性格。",
            selected_fields=("personality",),
        )

    assert captured.value.details["failure_category"] == "json_parse"
    assert captured.value.message == "AI 返回内容格式不符合要求。"
    assert raw not in caplog.text


def test_fake_provider_transport_failure_is_not_reported_as_contract_failure() -> None:
    provider = FakeProvider(
        [ProviderClientError("provider", retryable=False, status_code=502)]
    )
    model = LiveLLMAdapter(provider, provider="deepseek", model="deepseek-flash", max_retries=0)

    with pytest.raises(WebApplicationError) as captured:
        edit_suggestions.generate_existing_edit_suggestion(
            model,
            target_character_id="char_test_001",
            target_name="Synthetic Character",
            current_values={"personality": ["谨慎"]},
            accepted_changes={},
            request="调整性格。",
            selected_fields=("personality",),
        )

    assert captured.value.details["failure_category"] == "provider_failure"
    assert captured.value.code == "CHARACTER_EDIT_PROVIDER_FAILED"


def test_fake_provider_schema_type_mismatch_reports_safe_field_path() -> None:
    provider = FakeProvider(
        [ProviderCompletion(text=_response([{"field": "personality", "value": "not-a-list"}]))]
    )
    model = LiveLLMAdapter(provider, provider="deepseek", model="deepseek-flash", max_retries=0)

    with pytest.raises(WebApplicationError) as captured:
        edit_suggestions.generate_existing_edit_suggestion(
            model,
            target_character_id="char_test_001",
            target_name="Synthetic Character",
            current_values={"personality": ["谨慎"]},
            accepted_changes={},
            request="调整性格。",
            selected_fields=("personality",),
        )

    assert captured.value.details["failure_category"] == "schema_mismatch"
    assert captured.value.details["field_paths"] == ["personality"]


def test_fake_provider_out_of_scope_field_is_rejected() -> None:
    provider = FakeProvider(
        [ProviderCompletion(text=_response([{"field": "name", "value": "Another Name"}]))]
    )
    model = LiveLLMAdapter(provider, provider="deepseek", model="deepseek-flash", max_retries=0)

    with pytest.raises(WebApplicationError) as captured:
        edit_suggestions.generate_existing_edit_suggestion(
            model,
            target_character_id="char_test_001",
            target_name="Synthetic Character",
            current_values={"personality": ["谨慎"]},
            accepted_changes={},
            request="调整性格。",
            selected_fields=("personality",),
        )

    assert captured.value.details["failure_category"] == "out_of_scope_fields"
    assert captured.value.details["field_paths"] == ["name"]
    assert captured.value.message == "修改建议包含无法应用的字段。"


def test_fake_provider_truncation_has_distinct_user_error() -> None:
    provider = FakeProvider(
        [ProviderCompletion(text='{"schema_version":"character_edit_proposal_v1', finish_reason="length")]
    )
    model = LiveLLMAdapter(provider, provider="deepseek", model="deepseek-flash", max_retries=0)

    with pytest.raises(WebApplicationError) as captured:
        edit_suggestions.generate_existing_edit_suggestion(
            model,
            target_character_id="char_test_001",
            target_name="Synthetic Character",
            current_values={"personality": ["谨慎"]},
            accepted_changes={},
            request="调整性格。",
            selected_fields=("personality",),
        )

    assert captured.value.details["failure_category"] == "truncated"
    assert captured.value.details["finish_reason"] == "length"
    assert "输出未完成" in captured.value.message


def test_proposal_conversion_failure_is_reported_separately(monkeypatch) -> None:
    provider = FakeProvider(
        [ProviderCompletion(text=_response([{"field": "personality", "value": ["更善于倾听"]}]))]
    )
    model = LiveLLMAdapter(provider, provider="deepseek", model="deepseek-flash", max_retries=0)

    def fail_mapping(*args, **kwargs):
        raise ValueError("synthetic mapper failure")

    monkeypatch.setattr(edit_suggestions, "_map_proposal_to_history", fail_mapping)
    with pytest.raises(WebApplicationError) as captured:
        edit_suggestions.generate_existing_edit_suggestion(
            model,
            target_character_id="char_test_001",
            target_name="Synthetic Character",
            current_values={"personality": ["谨慎"]},
            accepted_changes={},
            request="调整性格。",
            selected_fields=("personality",),
        )

    assert captured.value.details["failure_category"] == "mapping_failure"
    assert captured.value.message == "AI 返回的数据无法转换为角色修改提案。"
