"""Diagnostics contract tests for Stage A mechanic-direction responses.

WHY these exist: a real exploration call returned HTTP 200 with
``finish_reason=stop`` inside the output budget, yet the run reported a bare
``malformed_response``. Nothing recorded what the provider actually sent, so the
cause was indistinguishable between "model wrote bad JSON", "root shape wrong"
and "one field violates the contract". These tests pin the distinctions we now
make, using fixed offline payloads only — no provider is called.
"""

from __future__ import annotations

import json
from collections import deque

import pytest
from pydantic import ValidationError

from agents import (
    AgentPrompt,
    LiveLLMAdapter,
    NpcCharacterView,
    NpcRuntimeView,
    ProviderCompletion,
)
from agents.live_llm import set_malformed_response_listener
from character_intelligence.combat_mechanic_exploration import (
    COMBAT_MECHANIC_DIRECTIONS,
    MechanicDirectionSet,
)


def _direction(**overrides: object) -> dict:
    """A minimal direction that satisfies every field contract."""

    payload: dict = {
        "direction_id": "vector_return",
        "working_name": "折刃归锋",
        "player_decision": "是否以本体介入来袭碰撞，还是保存护臂刃等待下一次更优方向。",
        "action_relations": ["basic_attack", "e"],
        "relation_note": "普攻建立判定矢量，E 沿该方向折返追击。",
        "payoff_and_limits": "方向正确时追加伤害，但无法消除动能，未介入则无判定矢量。",
        "team_hook": "队友制造可介入的碰撞方向时收益最高。",
        "identity_link": "折叠护臂刃的介入方式直接决定矢量来源。",
        "capability_gap": "runtime_supported",
    }
    payload.update(overrides)
    return payload


def _direction_set(count: int = 3) -> dict:
    directions = []
    for index in range(count):
        directions.append(_direction(direction_id=f"vec_{index}", working_name=f"方向{index}"))
    return {"schema_version": COMBAT_MECHANIC_DIRECTIONS, "directions": directions}


# --- 1. the happy path -------------------------------------------------------


def test_three_valid_directions_pass_strict_validation() -> None:
    parsed = MechanicDirectionSet.model_validate(_direction_set(3))

    assert len(parsed.directions) == 3
    assert parsed.schema_version == COMBAT_MECHANIC_DIRECTIONS


# --- 2. missing required field ----------------------------------------------


def test_missing_required_field_reports_the_field_path() -> None:
    payload = _direction_set(2)
    del payload["directions"][0]["team_hook"]

    with pytest.raises(ValidationError) as captured:
        MechanicDirectionSet.model_validate(payload)

    locations = [".".join(str(part) for part in item["loc"]) for item in captured.value.errors()]
    assert any("team_hook" in location for location in locations), locations
    assert any(item["type"] == "missing" for item in captured.value.errors())


# --- 3. gap_note conflicts with capability_gap ------------------------------


def test_gap_note_conflicts_are_rejected_both_ways() -> None:
    unimplemented_without_note = _direction_set(2)
    unimplemented_without_note["directions"][0]["capability_gap"] = "requires_unimplemented_runtime"

    with pytest.raises(ValidationError) as missing_note:
        MechanicDirectionSet.model_validate(unimplemented_without_note)
    assert "gap_note" in str(missing_note.value)

    supported_with_note = _direction_set(2)
    supported_with_note["directions"][0]["gap_note"] = "unsupported: no offbeat scheduler"

    with pytest.raises(ValidationError) as extra_note:
        MechanicDirectionSet.model_validate(supported_with_note)
    assert "reserved for unimplemented" in str(extra_note.value)


# --- 4. duplicated action reference -----------------------------------------


def test_duplicate_action_references_are_rejected() -> None:
    payload = _direction_set(2)
    payload["directions"][0]["action_relations"] = ["basic_attack", "basic_attack"]

    with pytest.raises(ValidationError) as captured:
        MechanicDirectionSet.model_validate(payload)

    assert "must not repeat an action" in str(captured.value)


# --- 5. invalid JSON ---------------------------------------------------------


def test_invalid_json_is_graded_as_invalid_json() -> None:
    with pytest.raises(Exception) as captured:
        LiveLLMAdapter._parse_segments("这不是 JSON")

    error = captured.value
    assert getattr(error, "reason_code", None) == "INVALID_JSON"


# --- 6. wrong direction count ------------------------------------------------


@pytest.mark.parametrize("count", [1, 4])
def test_direction_count_outside_bounds_is_rejected(count: int) -> None:
    with pytest.raises(ValidationError) as captured:
        MechanicDirectionSet.model_validate(_direction_set(count))

    types = {item["type"] for item in captured.value.errors()}
    assert types & {"too_short", "too_long"}, types


# --- 7. the regression that started this task -------------------------------


def test_exploration_payload_parsed_as_grounded_response_is_named_as_structure_mismatch() -> None:
    """A direction document handed to the grounded-response parser must not read
    as an opaque malformed response; the observed root keys must be recorded."""

    payload = _direction_set(3)

    with pytest.raises(Exception) as captured:
        LiveLLMAdapter._parse_segments(__import__("json").dumps(payload))

    error = captured.value
    assert getattr(error, "reason_code", None) == "WRONG_TOP_LEVEL_TYPE"
    diagnostics = getattr(error, "finalization_diagnostics", None) or {}
    assert diagnostics.get("expected_top_level_keys") == ["segments"]
    assert set(diagnostics.get("observed_top_level_keys", [])) == {"schema_version", "directions"}


# --- 8. the opt-in capture hook ---------------------------------------------


def test_listener_registration_is_explicit_and_reversible() -> None:
    """The capture hook must stay off unless a local diagnostic explicitly arms it."""

    import agents.live_llm as live_llm

    def listener(text: str, error: Exception) -> None:  # pragma: no cover - not invoked here
        raise AssertionError("must not be called during registration")

    assert live_llm._malformed_response_listener is None

    set_malformed_response_listener(listener)
    try:
        assert live_llm._malformed_response_listener is listener
    finally:
        set_malformed_response_listener(None)

    assert live_llm._malformed_response_listener is None


def test_static_parser_never_invokes_the_capture_hook() -> None:
    """WHY: capture belongs to the adapter failure path, which has the provider
    request context. The pure parser must stay free of side effects so it can be
    used from validation code without writing anything to disk."""

    called: list[str] = []

    def listener(text: str, error: Exception) -> None:  # pragma: no cover - guard
        called.append(text)

    set_malformed_response_listener(listener)
    try:
        with pytest.raises(Exception):
            LiveLLMAdapter._parse_segments("{}")
    finally:
        set_malformed_response_listener(None)

    assert called == []


# --- 9. the real adapter chain (not just Pydantic) --------------------------

from agents import ModelMalformedResponseError  # noqa: E402


class _FakeProviderClient:
    """Minimal stand-in for a provider client returning one fixed completion."""

    def __init__(self, outcomes: list[object]) -> None:
        self.outcomes = deque(outcomes)

    def complete(self, **request: object) -> ProviderCompletion:
        outcome = self.outcomes.popleft()
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome  # type: ignore[return-value]


def _adapter_for(payload: str) -> LiveLLMAdapter:
    return LiveLLMAdapter(
        _FakeProviderClient([ProviderCompletion(text=payload, finish_reason="stop")]),
        provider="deepseek",
        model="deepseek-flash",
        sleep=lambda _: None,
    )


def _prompt_for(response_format: str) -> AgentPrompt:
    return AgentPrompt(
        system_contract="Return the requested JSON object.",
        character=NpcCharacterView("c", "C", "", (), (), "", "", (), "", ""),
        runtime=NpcRuntimeView("s", "", None, (), ()),
        messages=(),
        available_tools=(),
        session_id="diagnostics",
        turn_number=1,
        response_format=response_format,
    )


def test_adapter_routes_direction_payload_into_structured_output() -> None:
    """The regression this task fixes: a root object with directions must reach
    structured_output instead of being rejected by the grounded-response parser."""

    adapter = _adapter_for(json.dumps(_direction_set(3), ensure_ascii=False))

    turn = adapter.generate(_prompt_for(COMBAT_MECHANIC_DIRECTIONS))

    assert turn.structured_output is not None
    parsed = MechanicDirectionSet.model_validate(turn.structured_output)
    assert len(parsed.directions) == 3
    assert parsed.schema_version == COMBAT_MECHANIC_DIRECTIONS


def test_adapter_keeps_field_level_errors_reachable_after_parse() -> None:
    """Parsing succeeds, so the contract validator still reports the exact field."""

    payload = _direction_set(2)
    del payload["directions"][0]["team_hook"]

    turn = _adapter_for(json.dumps(payload, ensure_ascii=False)).generate(
        _prompt_for(COMBAT_MECHANIC_DIRECTIONS)
    )

    with pytest.raises(ValidationError) as captured:
        MechanicDirectionSet.model_validate(turn.structured_output)

    locations = [".".join(str(part) for part in item["loc"]) for item in captured.value.errors()]
    assert any("team_hook" in location for location in locations), locations


def test_adapter_still_rejects_invalid_json_for_directions() -> None:
    with pytest.raises(ModelMalformedResponseError) as captured:
        _adapter_for("这不是 JSON").generate(_prompt_for(COMBAT_MECHANIC_DIRECTIONS))

    assert captured.value.reason_code == "INVALID_JSON"


def test_adapter_still_rejects_non_object_direction_payload() -> None:
    with pytest.raises(ModelMalformedResponseError) as captured:
        _adapter_for("[1, 2, 3]").generate(_prompt_for(COMBAT_MECHANIC_DIRECTIONS))

    assert captured.value.reason_code == "WRONG_TOP_LEVEL_TYPE"


def test_concept_ir_contract_still_routes_to_structured_parsing() -> None:
    """The single-shot Stage A path must keep using structured parsing."""

    payload = {"schema_version": "combat_skillkit_concept_ir_v2"}

    turn = _adapter_for(json.dumps(payload)).generate(
        _prompt_for("combat_skillkit_concept_ir_v2")
    )

    assert turn.structured_output == payload
