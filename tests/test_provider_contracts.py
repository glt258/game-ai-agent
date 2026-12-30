from __future__ import annotations

import copy
import json
import re
from collections import deque
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import pytest

from agents import (
    PROVIDER_PROFILES,
    AgentPrompt,
    CharacterAuthoringView,
    CharacterGenerationRuntimeView,
    ConversationMessage,
    LiveLLMAdapter,
    LiveLLMSettings,
    ModelAuthenticationError,
    ModelCapabilityError,
    ModelConfigurationError,
    ModelMalformedResponseError,
    ModelProviderError,
    ModelRateLimitError,
    ModelTimeoutError,
    ProviderCapabilities,
    ProviderClientError,
    ProviderCompletion,
    ProviderProfile,
    ProviderToolCall,
    ResponseMode,
    ThinkingModeBehavior,
    ToolDefinition,
    TransportFamily,
    resolve_provider_profile,
)
from agents.response_contracts import (
    CHARACTER_DRAFT_RESPONSE_CONTRACT,
    response_contract_for,
)
from character_skill import ProtocolSkillKitCandidate, SkillKitShapeError, parse_candidate


@dataclass(frozen=True)
class ProviderContractCase:
    provider: str
    model: str
    base_url: str | None
    profile: ProviderProfile


def _provider_contract_cases() -> tuple[ProviderContractCase, ...]:
    cases = [
        ProviderContractCase("openai", "contract-model", None, PROVIDER_PROFILES["openai"]),
        ProviderContractCase(
            "deepseek",
            "deepseek-flash",
            PROVIDER_PROFILES["deepseek"].default_base_url,
            PROVIDER_PROFILES["deepseek"],
        ),
        ProviderContractCase(
            "openai_compatible",
            "gateway-model",
            "https://gateway.example.test/v1",
            PROVIDER_PROFILES["openai_compatible"],
        ),
    ]
    return tuple(cases)


PROVIDER_CONTRACT_CASES = _provider_contract_cases()


def _validate_json_schema(value: Any, schema: Mapping[str, Any], root: Mapping[str, Any]) -> None:
    if "$ref" in schema:
        reference = schema["$ref"]
        assert isinstance(reference, str) and reference.startswith("#/$defs/")
        definition = root["$defs"][reference.removeprefix("#/$defs/")]
        _validate_json_schema(value, definition, root)
        return
    if "oneOf" in schema or "anyOf" in schema:
        keyword = "oneOf" if "oneOf" in schema else "anyOf"
        matches = 0
        for option in schema[keyword]:
            try:
                _validate_json_schema(value, option, root)
            except AssertionError:
                continue
            matches += 1
        assert matches == (1 if keyword == "oneOf" else 1)
        return
    if "enum" in schema:
        assert value in schema["enum"]
    declared_type = schema.get("type")
    if declared_type is not None:
        types = declared_type if isinstance(declared_type, list) else [declared_type]
        type_matches = {
            "object": isinstance(value, Mapping),
            "array": isinstance(value, list),
            "string": isinstance(value, str),
            "integer": isinstance(value, int) and not isinstance(value, bool),
            "null": value is None,
        }
        assert any(type_matches.get(item, False) for item in types)
    if "pattern" in schema:
        assert isinstance(value, str)
        assert re.fullmatch(schema["pattern"], value)
    if isinstance(value, Mapping) and declared_type == "object":
        required = set(schema.get("required", ()))
        assert required <= set(value)
        properties = schema.get("properties", {})
        if schema.get("additionalProperties") is False:
            assert set(value) <= set(properties)
        for key, item in value.items():
            if key in properties:
                _validate_json_schema(item, properties[key], root)
    if isinstance(value, list) and declared_type == "array" and "items" in schema:
        for item in value:
            _validate_json_schema(item, schema["items"], root)


def _public_skill_candidates() -> tuple[dict[str, Any], ...]:
    fixture_path = (
        Path(__file__).resolve().parents[1]
        / "evals"
        / "fixtures"
        / "character_skill_interface_prototype_cases_v0.1.1.public.json"
    )
    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    return tuple(row["candidate"] for row in fixture["cases"])


def test_character_skill_kit_contract_is_independent_and_strict():
    contract = response_contract_for("character_skill_kit")

    assert contract.name == "character_skill_kit"
    assert contract.strict is True
    assert contract.json_schema is not None
    assert contract is not CHARACTER_DRAFT_RESPONSE_CONTRACT
    assert contract.json_schema is not CHARACTER_DRAFT_RESPONSE_CONTRACT.json_schema


def test_live_adapter_normalizes_character_skill_kit_as_structured_output():
    payload = {
        "schema_version": "skill-kit-candidate/0.1.1",
        "entries": [],
        "feedback_relations": [],
        "resources": [],
        "states": [],
        "summons": [],
        "role_evidence": [],
        "display_summary": "",
    }
    client = ContractClient([ProviderCompletion(text=json.dumps(payload))])
    adapter = LiveLLMAdapter(
        client,
        provider="openai",
        model="skill-kit-model",
        profile=PROVIDER_PROFILES["openai"],
    )

    turn = adapter.generate(replace(_prompt(with_tools=False), response_format="character_skill_kit"))

    request = client.requests[0]
    assert request["response_contract"]["name"] == "character_skill_kit"
    assert request["response_contract"]["mode"] == ResponseMode.JSON_OBJECT.value
    assert turn.structured_output == payload
    assert turn.text == json.dumps(payload)


def test_character_skill_kit_schema_and_parser_accept_all_public_cases():
    contract = response_contract_for("character_skill_kit")
    assert contract.json_schema is not None
    schema = contract.json_schema

    for candidate_payload in _public_skill_candidates():
        _validate_json_schema(candidate_payload, schema, schema)
        parsed = parse_candidate(candidate_payload)
        assert isinstance(parsed, ProtocolSkillKitCandidate)


@pytest.mark.parametrize(
    "mutation",
    [
        lambda candidate: candidate.update({"unexpected": True}),
        lambda candidate: candidate.pop("display_summary"),
        lambda candidate: candidate["entries"].append({"ability_id": "bad"}),
        lambda candidate: candidate["entries"][0].update({"mode": "unsupported"}),
        lambda candidate: candidate["entries"][0].update({"ability_id": "Bad ID"}),
    ],
)
def test_character_skill_kit_schema_and_parser_reject_same_shape_mutations(mutation):
    candidate = copy.deepcopy(_public_skill_candidates()[0])
    mutation(candidate)
    contract = response_contract_for("character_skill_kit")
    assert contract.json_schema is not None

    with pytest.raises(AssertionError):
        _validate_json_schema(candidate, contract.json_schema, contract.json_schema)
    with pytest.raises(SkillKitShapeError):
        parse_candidate(candidate)


def test_character_draft_contract_and_default_routing_remain_unchanged():
    assert response_contract_for("character_draft") is CHARACTER_DRAFT_RESPONSE_CONTRACT
    hybrid_contract = response_contract_for("hybrid_semantic_ir")
    assert hybrid_contract.name == "hybrid_semantic_ir"
    assert hybrid_contract.strict is True
    assert hybrid_contract.json_schema is None
    assert response_contract_for("unknown-format").name == "text"


def test_direct_deepseek_profile_keeps_tool_and_structured_output_contract():
    profile = PROVIDER_PROFILES["deepseek"]
    assert profile.capabilities.supports_tools
    assert profile.capabilities.supports_json_object
    assert profile.capabilities.thinking_mode_behavior is ThinkingModeBehavior.DISABLED
    assert profile.provider_options == {"extra_body": {"thinking": {"type": "disabled"}}}


def test_opencode_go_route_is_registered_with_its_required_session_header():
    """Restored 2026-12-14 for the new inference gateway.

    The gateway refuses to route a completion without `x-opencode-session`, so
    the header is declared on the trusted profile instead of request options.
    """

    from agents.provider_profiles import (
        OPENCODE_GO_BASE_URL,
        OPENCODE_GO_PROVIDER_ID,
        OPENCODE_GO_SESSION_HEADER,
    )

    profile = resolve_provider_profile(OPENCODE_GO_PROVIDER_ID, "deepseek-v4.1-flash")
    assert profile.default_base_url == OPENCODE_GO_BASE_URL
    assert profile.transport_family is TransportFamily.OPENAI_CHAT_COMPLETIONS
    assert profile.default_headers.get(OPENCODE_GO_SESSION_HEADER)
    # The header requirement must not leak into request options, which stay
    # barred from injecting headers.
    assert "extra_headers" not in dict(profile.provider_options)


class ContractClient:
    def __init__(self, outcomes: list[Any]) -> None:
        self.outcomes = deque(outcomes)
        self.requests: list[dict[str, Any]] = []

    def complete(self, **request: Any) -> ProviderCompletion:
        self.requests.append(request)
        outcome = self.outcomes.popleft()
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


def _prompt(*, with_tools: bool = True) -> AgentPrompt:
    tools = (
        ToolDefinition(
            "search_lore",
            "Search safe Lore",
            {
                "type": "object",
                "additionalProperties": False,
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        ),
    ) if with_tools else ()
    return AgentPrompt(
        "contract",
        CharacterAuthoringView("character_authoring", "test", ("lore",)),
        CharacterGenerationRuntimeView("request", "brief", (), (), (), ()),
        (ConversationMessage("user", "{}"),),
        tools,
        "provider-contract",
        1,
        response_format="character_draft",
    )


@pytest.mark.parametrize("case", PROVIDER_CONTRACT_CASES, ids=lambda case: f"{case.provider}:{case.model}")
def test_provider_profile_contract_matrix_config_and_routing(case):
    environment = {
        "NPC_LLM_PROVIDER": case.provider,
        "NPC_LLM_MODEL": case.model,
        "NPC_LLM_API_KEY": "placeholder-test-key",
    }
    if case.provider == "openai_compatible":
        environment["NPC_LLM_BASE_URL"] = case.base_url or ""

    settings = LiveLLMSettings.from_environment(environment)

    assert settings.provider == case.provider
    assert settings.model == case.model
    assert settings.base_url == case.base_url
    assert settings.transport is TransportFamily.OPENAI_CHAT_COMPLETIONS
    assert settings.profile.capabilities.supports_tools
    assert settings.profile.capabilities.supports_json_object


@pytest.mark.parametrize("case", PROVIDER_CONTRACT_CASES, ids=lambda case: f"{case.provider}:{case.model}")
def test_provider_profile_contract_matrix_tools_and_structured_output(case):
    client = ContractClient(
        [
            ProviderCompletion(
                tool_calls=(
                    ProviderToolCall("provider-call", "search_lore", '{"query":"public"}'),
                ),
                request_id="request-id",
            )
        ]
    )
    adapter = LiveLLMAdapter(
        client,
        provider=case.provider,
        model=case.model,
        profile=case.profile,
        sleep=lambda _: None,
    )

    turn = adapter.generate(_prompt())

    request = client.requests[0]
    assert request["model"] == case.model
    assert request["tools"][0]["function"]["name"] == "search_lore"
    assert request["response_contract"]["mode"] == "json_object"
    assert turn.tool_calls[0].id == "provider-call"
    assert turn.tool_calls[0].arguments == {"query": "public"}
    assert turn.invocation is not None
    assert turn.invocation.provider == case.provider
    assert turn.invocation.transport == "openai_chat_completions"
    assert turn.invocation.response_contract == "json_object"


@pytest.mark.parametrize("case", PROVIDER_CONTRACT_CASES, ids=lambda case: f"{case.provider}:{case.model}")
@pytest.mark.parametrize(
    ("failure", "error_type", "attempts"),
    [
        (ProviderClientError("authentication", retryable=False, status_code=401), ModelAuthenticationError, 1),
        (ProviderClientError("timeout", retryable=True), ModelTimeoutError, 2),
        (ProviderClientError("rate_limit", retryable=True, status_code=429), ModelRateLimitError, 2),
        (ProviderClientError("provider", retryable=True, status_code=500), ModelProviderError, 2),
    ],
)
def test_provider_profile_contract_matrix_normalizes_failures(case, failure, error_type, attempts):
    client = ContractClient([failure for _ in range(attempts)])
    adapter = LiveLLMAdapter(
        client,
        provider=case.provider,
        model=case.model,
        profile=case.profile,
        max_retries=1,
        sleep=lambda _: None,
    )

    with pytest.raises(error_type) as captured:
        adapter.generate(_prompt())

    assert len(client.requests) == attempts
    assert captured.value.audit is not None
    assert captured.value.audit.provider == case.provider
    assert captured.value.audit.transport == "openai_chat_completions"


@pytest.mark.parametrize("case", PROVIDER_CONTRACT_CASES, ids=lambda case: f"{case.provider}:{case.model}")
def test_provider_profile_contract_matrix_rejects_malformed_structured_json(case):
    client = ContractClient([ProviderCompletion(text="not-json")])
    adapter = LiveLLMAdapter(
        client,
        provider=case.provider,
        model=case.model,
        profile=case.profile,
    )

    with pytest.raises(ModelMalformedResponseError, match="not valid CharacterDraft JSON"):
        adapter.generate(_prompt(with_tools=False))

    assert len(client.requests) == 1


def test_json_schema_capability_is_preferred_over_json_object():
    profile = replace(
        PROVIDER_PROFILES["openai"],
        capabilities=replace(
            PROVIDER_PROFILES["openai"].capabilities,
            supports_json_schema=True,
        ),
    )
    client = ContractClient([ProviderCompletion(text='{"draft_id":"draft_x"}')])
    adapter = LiveLLMAdapter(
        client,
        provider="openai",
        model="schema-capable-model",
        profile=profile,
    )

    turn = adapter.generate(_prompt(with_tools=False))

    contract = client.requests[0]["response_contract"]
    assert contract["mode"] == ResponseMode.JSON_SCHEMA.value
    assert contract["json_schema"]["type"] == "object"
    assert contract["json_schema"]["additionalProperties"] is False
    assert turn.structured_output == {"draft_id": "draft_x"}


@pytest.mark.parametrize(
    ("supports_tools", "supports_json_object", "message"),
    [
        (False, True, "does not support tool calls"),
        (True, False, "cannot satisfy strict"),
    ],
)
def test_capability_mismatch_fails_before_provider_call(
    supports_tools, supports_json_object, message
):
    capabilities = ProviderCapabilities(
        supports_tools=supports_tools,
        supports_json_schema=False,
        supports_json_object=supports_json_object,
        supports_parallel_tool_calls=False,
        thinking_mode_behavior=ThinkingModeBehavior.PROVIDER_DEFAULT,
    )
    profile = replace(PROVIDER_PROFILES["openai"], capabilities=capabilities)
    client = ContractClient([ProviderCompletion(text="unused")])
    adapter = LiveLLMAdapter(
        client,
        provider="openai",
        model="limited-model",
        profile=profile,
    )

    with pytest.raises(ModelCapabilityError, match=message):
        adapter.generate(_prompt(with_tools=not supports_tools))

    assert client.requests == []


def test_opencode_go_profile_headers_reach_the_client_construction(monkeypatch):
    """A profile header must be applied without going through request options."""

    import agents.openai_provider as provider_module
    from agents.provider_profiles import (
        OPENCODE_GO_PROVIDER_ID,
        OPENCODE_GO_SESSION_HEADER,
    )

    profile = resolve_provider_profile(OPENCODE_GO_PROVIDER_ID, "deepseek-v4.1-flash")
    captured: dict[str, Any] = {}

    class _FakeOpenAI:
        def __init__(self, **kwargs: Any) -> None:
            captured.update(kwargs)

    monkeypatch.setattr(provider_module.openai, "OpenAI", _FakeOpenAI)
    provider_module.OpenAIChatClient(
        api_key="placeholder-test-key",
        base_url=profile.default_base_url,
        provider=profile.logical_provider,
        timeout_seconds=5,
        request_options=dict(profile.provider_options),
        default_headers=dict(profile.default_headers),
    )

    assert captured["default_headers"][OPENCODE_GO_SESSION_HEADER]
    # request_options still cannot carry headers.
    assert "extra_headers" not in captured


@pytest.mark.parametrize("transport", ["responses", "messages"])
def test_recognized_unimplemented_transports_fail_before_client_construction(transport):
    environment = {
        "NPC_AGENT_MODEL": "live",
        "NPC_LLM_PROVIDER": "openai",
        "NPC_LLM_MODEL": "future-model",
        "NPC_LLM_API_KEY": "placeholder-test-key",
        "NPC_LLM_TRANSPORT": transport,
    }
    from agents import model_from_environment

    with pytest.raises(ModelCapabilityError, match="recognized but not implemented"):
        model_from_environment(environment, client=ContractClient([]))


def test_invalid_transport_override_fails_fast():
    with pytest.raises(ModelConfigurationError, match="NPC_LLM_TRANSPORT"):
        resolve_provider_profile(
            "deepseek", "deepseek-flash", transport_override="banana"
        )
