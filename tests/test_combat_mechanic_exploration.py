"""Offline tests for the opt-in multi-direction mechanic exploration strategy.

Scope split: ``tests/test_combat_designer_v2.py`` and
``test_combat_designer_staged_generation.py`` cover the production single-shot
Stage A path. This file covers the new optional strategy plus the contract it
introduces, and it asserts that the single-shot path is still the default.

Every call here is served by a scripted in-process model or by pure contract
validation. No provider is contacted, so no paid call can happen.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import pytest
from pydantic import ValidationError
from synthetic_combat_world import build_synthetic_combat_world
from test_combat_skillkit_compact_generation import _concept_v2

from agents.errors import ModelConfigurationError
from agents.models import ModelTurn
from agents.response_contracts import response_contract_for
from character_intelligence.combat_mechanic_exploration import (
    COMBAT_MECHANIC_DIRECTIONS,
    MechanicDirection,
    MechanicDirectionSet,
    MechanicExplorationError,
    MechanicExplorationPolicy,
    build_direction_constraint,
    build_exploration_prompt,
    exploration_audit,
    find_duplicate_directions,
    select_direction,
)
from character_intelligence.combat_skillkit_creative_ir import (
    CANON_STANDARD_GROWTH_CURVE_ID,
    COMBAT_SKILLKIT_CONCEPT_IR_V2,
)
from persistence import PersistenceUnitOfWork
from web.services.combat_designer import (
    CombatSkillKitDesignerApplication,
    _StagedGenerationFailure,
)
from web.services.combat_world import LocalCombatWorldAdapter

CHARACTER_ID = "test_striker"
BRIEF = "合成突击手：凝霜强袭开服主 C，设计完整晶裂队技能组。"


# --- fixtures -------------------------------------------------------------


def _direction(
    direction_id: str = "reactive_detonation",
    *,
    actions: list[str] | None = None,
    decision: str = "普攻叠满引信后必须改用 E 引爆，否则引信会在下一次受击时失效。",
    gap: str = "runtime_supported",
    gap_note: str | None = None,
) -> dict:
    return {
        "direction_id": direction_id,
        "working_name": "自适应引爆",
        "player_decision": decision,
        "action_relations": actions or ["basic_attack", "e", "q"],
        "relation_note": "普攻积累引信，E 消耗引信换取爆发，Q 决定引爆的扩散方向。",
        "payoff_and_limits": "引信越高爆发越强，但拖太久会因受击而清零。",
        "team_hook": "队友可以在引信满时补控，让引爆命中更多目标。",
        "identity_link": "她习惯先观察再动手，因此机制奖励耐心而非抢先开火。",
        "capability_gap": gap,
        "gap_note": gap_note,
    }


def _directions() -> list[dict]:
    """Three directions with genuinely different operating logic."""

    return [
        _direction(),
        {
            "direction_id": "ally_transfer",
            "working_name": "支援转接",
            "player_decision": "支援位队友进入支援切换窗口时，应把 Q 的收益转给他而不是自己吃。",
            "action_relations": ["support_switch", "q", "support"],
            "relation_note": "支援切换开启窗口，Q 把增伤转接给队友，支援动作延长窗口。",
            "payoff_and_limits": "转接的收益高于自用，但会占用自己的 Q 冷却。",
            "team_hook": "队友可以主动进入支援切换来触发转接。",
            "identity_link": "她更擅长把机会让给别人，机制因此以让位为核心。",
            "capability_gap": "runtime_supported",
            "gap_note": None,
        },
        {
            "direction_id": "damage_type_counter",
            "working_name": "伤害类型反制",
            "player_decision": "需要根据最近承受的伤害类型决定 R 的反制形态。",
            "action_relations": ["passive", "r", "e"],
            "relation_note": "被动记录最近伤害类型，R 按类型切换反制形态，E 重置记录。",
            "payoff_and_limits": "针对正确类型的反制收益极高，判断错误则收益归零。",
            "team_hook": "队友可以刻意改变伤害类型来喂养反制形态。",
            "identity_link": "她的战场经验体现为对伤害来源的记忆。",
            "capability_gap": "requires_unimplemented_runtime",
            "gap_note": "Runtime 尚未记录最近承受的伤害类型。",
        },
    ]


# --- contract tests -------------------------------------------------------


def test_direction_requires_gap_note_for_unimplemented_mechanics():
    payload = _direction(gap="requires_unimplemented_runtime")

    with pytest.raises(ValidationError):
        MechanicDirection.model_validate(payload)


def test_direction_rejects_gap_note_for_supported_mechanics():
    payload = _direction(gap="runtime_supported", gap_note="不该出现在这里")

    with pytest.raises(ValidationError):
        MechanicDirection.model_validate(payload)


def test_direction_rejects_repeated_actions():
    payload = _direction(actions=["e", "q", "e"])

    with pytest.raises(ValidationError):
        MechanicDirection.model_validate(payload)


def test_direction_rejects_actions_outside_the_runtime_contract():
    payload = _direction(actions=["basic_attack", "ultimate"])

    with pytest.raises(ValidationError):
        MechanicDirection.model_validate(payload)


def test_direction_set_accepts_two_or_three_and_rejects_one():
    with pytest.raises(ValidationError):
        MechanicDirectionSet.model_validate({"directions": _directions()[:1]})

    with pytest.raises(ValidationError):
        MechanicDirectionSet.model_validate({"directions": _directions() + [_direction("extra_one")]})


def test_direction_set_rejects_duplicate_ids():
    duplicated = _directions()
    duplicated[1]["direction_id"] = duplicated[0]["direction_id"]

    with pytest.raises(ValidationError):
        MechanicDirectionSet.model_validate({"directions": duplicated})


def test_policy_rejects_out_of_range_direction_count():
    for count in (1, 4):
        with pytest.raises(MechanicExplorationError):
            MechanicExplorationPolicy(direction_count=count)


def test_policy_requires_explicit_selection_when_auto_select_is_none():
    with pytest.raises(MechanicExplorationError):
        MechanicExplorationPolicy(auto_select="none")


def test_response_contract_is_strict_and_requires_the_version():
    contract = response_contract_for(COMBAT_MECHANIC_DIRECTIONS)

    assert contract.strict is True
    assert "schema_version" in contract.json_schema["required"]


def test_degraded_transport_still_receives_the_direction_schema():
    """DeepSeek cannot honour strict json_schema, so the schema must travel as text.

    WHY this matters for the A/B experiment: without the injection the directions
    call would have to infer the structure from prose alone, and the exploration
    arm would fail validation on the official endpoint.
    """

    from agents.live_llm import LiveLLMAdapter
    from agents.provider_profiles import PROVIDER_PROFILES
    from agents.provider_protocol import ResponseMode, negotiate_response_contract

    from character_intelligence.combat_mechanic_exploration import (
        build_exploration_prompt,
    )

    contract = response_contract_for(COMBAT_MECHANIC_DIRECTIONS)
    negotiated = negotiate_response_contract(
        contract, PROVIDER_PROFILES["deepseek"].capabilities
    )
    assert negotiated.mode is ResponseMode.JSON_OBJECT

    prompt = build_exploration_prompt(
        character=None,
        runtime=None,
        authoring_payload={},
        session_id="degraded-transport",
        direction_count=3,
        max_output_tokens=2048,
    )
    messages = [{"role": "system", "content": "base"}]

    guided = LiveLLMAdapter._include_negotiated_schema_guidance(prompt, messages, negotiated)

    assert len(guided[0]["content"]) > len("base")
    assert '"directions"' in guided[0]["content"]


# --- selection ------------------------------------------------------------


def _direction_set() -> MechanicDirectionSet:
    return MechanicDirectionSet.model_validate({"directions": _directions()})


def test_select_direction_prefers_an_explicit_id():
    policy = MechanicExplorationPolicy(selected_direction_id="damage_type_counter")

    selected = select_direction(_direction_set().directions, policy)

    assert selected.direction_id == "damage_type_counter"


def test_select_direction_fails_closed_for_an_unknown_id():
    policy = MechanicExplorationPolicy(selected_direction_id="does_not_exist")

    with pytest.raises(MechanicExplorationError) as raised:
        select_direction(_direction_set().directions, policy)

    assert raised.value.code == "MECHANIC_DIRECTION_NOT_FOUND"


def test_positional_selection_is_recorded_as_positional_not_quality():
    policy = MechanicExplorationPolicy()
    direction_set = _direction_set()
    selected = select_direction(direction_set.directions, policy)

    record = exploration_audit(direction_set, selected, policy, [])

    assert selected.direction_id == "reactive_detonation"
    assert record["selection_basis"] == "POSITIONAL_FIRST"


def test_explicit_selection_is_recorded_as_explicit():
    policy = MechanicExplorationPolicy(selected_direction_id="ally_transfer")
    direction_set = _direction_set()
    selected = select_direction(direction_set.directions, policy)

    record = exploration_audit(direction_set, selected, policy, [])

    assert record["selection_basis"] == "EXPLICIT_ID"


# --- duplicate hints (never a ranking) ------------------------------------


def test_duplicate_findings_flag_identical_action_and_decision():
    left = MechanicDirection.model_validate(_direction())
    right = MechanicDirection.model_validate(
        _direction("copy_of_same_logic", decision="普攻叠满引信后必须改用 E 引爆，否则引信会在下一次受击时失效。")
    )

    findings = find_duplicate_directions([left, right])

    assert [finding["code"] for finding in findings] == ["MECHANIC_DIRECTION_DUPLICATE"]


def test_duplicate_findings_ignore_different_action_sets():
    left = MechanicDirection.model_validate(_direction())
    right = MechanicDirection.model_validate(
        _direction("other", actions=["support_switch", "q", "support"])
    )

    assert find_duplicate_directions([left, right]) == []


def test_duplicate_findings_are_hints_not_scores():
    direction_set = _direction_set()

    findings = find_duplicate_directions(direction_set.directions)
    record = exploration_audit(
        direction_set, direction_set.directions[0], MechanicExplorationPolicy(), findings
    )

    # A hint never carries an ordering or a score field.
    assert record["duplicate_findings"] == []
    assert "rank" not in record
    assert "score" not in record


# --- prompt and constraint ------------------------------------------------


def test_exploration_prompt_carries_the_five_dimensions_and_a_budget():
    prompt = build_exploration_prompt(
        character=SimpleNamespace(name="测试角色"),
        runtime=SimpleNamespace(actions=("e", "q")),
        authoring_payload={"brief": BRIEF},
        session_id="exploration-test",
        direction_count=3,
        max_output_tokens=2048,
    )

    assert prompt.response_format == COMBAT_MECHANIC_DIRECTIONS
    assert prompt.max_output_tokens == 2048
    for dimension in ("玩家决策", "动作关系", "收益与限制", "团队协作", "角色辨识度"):
        assert dimension in prompt.system_contract
    # The anti-template rule must be explicit, not implied.
    assert "标记" in prompt.system_contract
    assert "层数" in prompt.system_contract
    assert "技能名列表" in prompt.system_contract


def test_direction_constraint_renders_every_dimension():
    direction = MechanicDirection.model_validate(_direction())

    text = build_direction_constraint(direction)

    assert "自适应引爆" in text
    assert "玩家决策" in text
    assert "basic_attack → e → q" in text
    assert "团队钩子" in text
    assert "角色辨识度" in text
    assert "不得改成另一套操作逻辑" in text


def test_direction_constraint_keeps_the_capability_gap_visible():
    direction = MechanicDirection.model_validate(
        _direction(
            "damage_type_counter",
            actions=["passive", "r", "e"],
            gap="requires_unimplemented_runtime",
            gap_note="Runtime 尚未记录最近承受的伤害类型。",
        )
    )

    text = build_direction_constraint(direction)

    assert "能力缺口" in text
    assert "尚未实现" in text


def test_exploration_audit_keeps_full_directions_for_later_comparison():
    direction_set = _direction_set()
    policy = MechanicExplorationPolicy()

    record = exploration_audit(
        direction_set, direction_set.directions[0], policy, []
    )

    assert record["direction_count"] == 3
    assert len(record["directions"]) == 3
    # Every dimension survives, so candidates stay comparable after the run.
    assert record["directions"][2]["capability_gap"] == "requires_unimplemented_runtime"
    assert record["directions"][2]["gap_note"].startswith("Runtime 尚未记录")
    assert record["requires_unimplemented_runtime"] is False


# --- integration with the staged generator --------------------------------


class _ScriptedModel:
    """Serve scripted structured output per response format; record prompts."""

    def __init__(self, *, directions: object | None = None, concept: object | None = None):
        self.prompts: list = []
        self._directions = directions
        self._concept = concept

    def generate(self, prompt):
        self.prompts.append(prompt)
        if prompt.response_format == COMBAT_MECHANIC_DIRECTIONS:
            if isinstance(self._directions, Exception):
                raise self._directions
            return ModelTurn(text="directions", structured_output=self._directions, finish_reason="stop")
        if prompt.response_format == COMBAT_SKILLKIT_CONCEPT_IR_V2:
            if isinstance(self._concept, Exception):
                raise self._concept
            return ModelTurn(text="concept", structured_output=self._concept, finish_reason="stop")
        raise AssertionError(f"unexpected response_format: {prompt.response_format}")


def _service(tmp_path, *, policy: MechanicExplorationPolicy | None) -> CombatSkillKitDesignerApplication:
    adapter = LocalCombatWorldAdapter(
        root=build_synthetic_combat_world(tmp_path / "combat-world")
    )
    adapter.standard_skill_growth_curve = lambda _character_id=None: {
        "curve_id": CANON_STANDARD_GROWTH_CURVE_ID,
        "factors": [str(Decimal("1") + Decimal(index) / Decimal("10")) for index in range(15)],
    }
    return CombatSkillKitDesignerApplication(
        tmp_path / "studio.sqlite3",
        world_adapter=adapter,
        live_provider_resolver=lambda: SimpleNamespace(
            route=SimpleNamespace(
                provider_id="deepseek",
                model_id="deepseek-flash",
                base_url="https://api.deepseek.com",
            ),
            api_key="test-only-secret",
        ),
        model_factory=lambda _settings: None,
        mechanic_exploration_policy=policy,
    )


def _run(service: CombatSkillKitDesignerApplication, run_id: str):
    prepared = service._prepare_staged_generation({
        "character_id": CHARACTER_ID,
        "brief": BRIEF,
        "scope": ["all"],
    })
    with PersistenceUnitOfWork(service.database_path) as unit:
        unit.combat_skillkit_generation_runs.create(
            run_id,
            character_id=CHARACTER_ID,
            source_fingerprint=prepared["source_fingerprint"],
            brief=BRIEF,
            character_context=prepared["character_context"],
            provider="deepseek",
            model="deepseek-flash",
            scope=["all"],
            base_kit=prepared["current_kit"],
            pipeline_version=4,
        )
    return service._load_generation_run(run_id)


def test_single_shot_path_stays_default_when_no_policy_is_configured(tmp_path):
    """No policy means exactly one provider call, exactly as before."""

    service = _service(tmp_path, policy=None)
    service.shutdown()
    run = _run(service, "default-path-run")
    model = _ScriptedModel(concept=_concept_v2().model_dump(mode="json"))

    concept = service._generate_concept_stage(run, model)

    assert concept is not None
    assert [prompt.response_format for prompt in model.prompts] == [COMBAT_SKILLKIT_CONCEPT_IR_V2]
    stored = service._load_generation_run("default-path-run")
    audit = stored.audits[-1]
    assert "mechanic_exploration" not in audit


def test_exploration_runs_two_calls_and_binds_the_selected_direction(tmp_path):
    policy = MechanicExplorationPolicy(selected_direction_id="ally_transfer")
    service = _service(tmp_path, policy=policy)
    service.shutdown()
    run = _run(service, "exploration-run")
    model = _ScriptedModel(
        directions={"directions": _directions()},
        concept=_concept_v2().model_dump(mode="json"),
    )

    concept = service._generate_concept_stage(run, model)

    assert concept is not None
    assert [prompt.response_format for prompt in model.prompts] == [
        COMBAT_MECHANIC_DIRECTIONS,
        COMBAT_SKILLKIT_CONCEPT_IR_V2,
    ]
    finalize_message = model.prompts[1].messages[0].content
    # The chosen direction, not the first one, must reach Stage A.
    assert "支援转接" in finalize_message
    assert "自适应引爆" not in finalize_message

    stored = service._load_generation_run("exploration-run")
    audit = stored.audits[-1]
    record = audit["mechanic_exploration"]
    assert record["selected_direction_id"] == "ally_transfer"
    assert record["selection_basis"] == "EXPLICIT_ID"
    assert record["direction_count"] == 3


def test_unimplemented_direction_is_preserved_as_a_gap_not_as_executable(tmp_path):
    policy = MechanicExplorationPolicy(selected_direction_id="damage_type_counter")
    service = _service(tmp_path, policy=policy)
    service.shutdown()
    run = _run(service, "gap-run")
    model = _ScriptedModel(
        directions={"directions": _directions()},
        concept=_concept_v2().model_dump(mode="json"),
    )

    service._generate_concept_stage(run, model)

    stored = service._load_generation_run("gap-run")
    record = stored.audits[-1]["mechanic_exploration"]

    assert record["requires_unimplemented_runtime"] is True
    declare = {item["direction_id"]: item for item in record["directions"]}
    assert declare["damage_type_counter"]["capability_gap"] == "requires_unimplemented_runtime"
    assert declare["reactive_detonation"]["capability_gap"] == "runtime_supported"


def test_exploration_provider_failure_does_not_fall_back_to_single_shot(tmp_path):
    policy = MechanicExplorationPolicy()
    service = _service(tmp_path, policy=policy)
    service.shutdown()
    run = _run(service, "exploration-failure-run")
    model = _ScriptedModel(directions=ModelConfigurationError("provider unavailable"))

    with pytest.raises(_StagedGenerationFailure) as raised:
        service._generate_concept_stage(run, model)

    assert raised.value.code == "COMBAT_SKILLKIT_MECHANIC_EXPLORATION_FAILED"
    assert raised.value.reason_code == "MECHANIC_EXPLORATION_PROVIDER_FAILURE"
    # The single-shot prompt must never be attempted after the failure.
    assert [prompt.response_format for prompt in model.prompts] == [COMBAT_MECHANIC_DIRECTIONS]


def test_invalid_directions_fail_without_persisting_a_concept(tmp_path):
    policy = MechanicExplorationPolicy()
    service = _service(tmp_path, policy=policy)
    service.shutdown()
    run = _run(service, "invalid-directions-run")
    model = _ScriptedModel(directions={"directions": _directions()[:1]})

    with pytest.raises(_StagedGenerationFailure) as raised:
        service._generate_concept_stage(run, model)

    assert raised.value.code == "COMBAT_SKILLKIT_MECHANIC_DIRECTIONS_INVALID"
    stored = service._load_generation_run("invalid-directions-run")
    assert stored.stage_status["core_concept"] != "SUCCEEDED"


def test_three_inputs_produce_three_different_audit_shapes(tmp_path):
    """The strategy keeps candidates distinguishable across different briefs.

    NOTE: the direction *content* below is scripted by the fake model, so this
    test proves the plumbing keeps candidates separate and selectable. It does not
    and cannot prove that a real provider produces more creative directions.
    """

    observed = []
    for index, scripted in enumerate(
        (
            [*_directions()[:2]],
            [_direction("threshold_hold", actions=["basic_attack", "support", "r"]), _directions()[1]],
            [_directions()[2], _direction("positioning_relay", actions=["e", "partner_attack", "q"])],
        )
    ):
        policy = MechanicExplorationPolicy()
        service = _service(tmp_path / f"case-{index}", policy=policy)
        service.shutdown()
        run = _run(service, f"case-{index}-run")
        model = _ScriptedModel(
            directions={"directions": scripted},
            concept=_concept_v2().model_dump(mode="json"),
        )

        service._generate_concept_stage(run, model)

        stored = service._load_generation_run(f"case-{index}-run")
        record = stored.audits[-1]["mechanic_exploration"]
        observed.append(
            (
                tuple(item["direction_id"] for item in record["directions"]),
                tuple(tuple(item["action_relations"]) for item in record["directions"]),
            )
        )

    assert len({identifiers for identifiers, _ in observed}) == 3
    assert len({actions for _, actions in observed}) == 3
