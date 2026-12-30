from __future__ import annotations

import json

import pytest

from agents.errors import ModelMalformedResponseError
from agents.live_llm import LiveLLMAdapter
from agents.models import AgentPrompt, ConversationMessage, NpcCharacterView, NpcRuntimeView
from agents.provider_profiles import resolve_provider_profile
from agents.provider_protocol import ProviderCompletion
from agents.response_contracts import response_contract_for


class FakeProviderClient:
    def __init__(self, text: str) -> None:
        self.text = text
        self.last_response_contract = None

    def complete(self, *, response_contract, **_kwargs) -> ProviderCompletion:
        self.last_response_contract = response_contract
        return ProviderCompletion(text=self.text, finish_reason="stop")


def _prompt() -> AgentPrompt:
    return AgentPrompt(
        system_contract="Return the strict Combat SkillKit V2 object.",
        character=NpcCharacterView(
            character_id="test_character", display_name="测试角色", occupation="designer",
            surface_traits=(), values=(), knowledge_style="", speech_style="",
            communication_habits=(), default_information_behavior="", public_address="测试角色",
        ),
        runtime=NpcRuntimeView(
            story_id="test_story", story_title="测试", participation_role=None,
            active_case_ids=(), active_incident_ids=(),
        ),
        messages=(ConversationMessage("user", "只使用合成数据。"),),
        available_tools=(),
        session_id="combat-kit-contract-test",
        turn_number=1,
        response_format="combat_skillkit_v2",
        authoring_payload={"brief": "测试完整角色技能组"},
    )


def test_combat_skillkit_v2_negotiates_strict_json_schema_without_age_field():
    contract = response_contract_for("combat_skillkit_v2")
    assert contract.name == "combat_skillkit_v2"
    assert contract.strict is True
    assert contract.json_schema is not None
    assert "schema_version" in contract.json_schema["required"]
    assert "age" not in contract.json_schema["properties"]
    assert "age_range" not in contract.json_schema["properties"]


def test_live_adapter_uses_structured_object_parser_for_v2_contract():
    response = {"schema_version": "combat-skillkit/2.0", "character_id": "synthetic"}
    provider = FakeProviderClient(json.dumps(response))
    model = LiveLLMAdapter(
        provider,
        provider="deepseek",
        model="deepseek-chat",
        profile=resolve_provider_profile("deepseek", "deepseek-chat"),
        max_retries=0,
    )

    turn = model.generate(_prompt())

    assert turn.structured_output == response
    assert provider.last_response_contract.name == "combat_skillkit_v2"
    assert provider.last_response_contract.mode in {"json_schema", "json_object"}


def test_live_adapter_rejects_malformed_v2_json():
    provider = FakeProviderClient("{not json")
    model = LiveLLMAdapter(
        provider,
        provider="deepseek",
        model="deepseek-chat",
        profile=resolve_provider_profile("deepseek", "deepseek-chat"),
        max_retries=0,
    )

    with pytest.raises(ModelMalformedResponseError):
        model.generate(_prompt())
