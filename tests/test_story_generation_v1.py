"""Tests for Story Generation V1 (Brief Contract, Canon Context, 3-Stage IR, LiveLLM, CLI)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping, Sequence

import pytest
from pydantic import ValidationError

from agents.live_llm import LiveLLMAdapter
from agents.models import ModelTurn, ModelUsage
from agents.provider_profiles import resolve_provider_profile
from agents.provider_protocol import NegotiatedResponseContract, ProviderCompletion
from agents.response_contracts import response_contract_for
from story_generation import (
    STORY_BLUEPRINT_V1,
    STORY_CONCEPT_SEARCH_V1,
    STORY_SCENE_SCRIPT_V1,
    DeterministicStoryGenerationModel,
    StoryBriefContract,
    StoryGenerationError,
    StoryGenerationV1Workflow,
    StoryPlanningContextAssembler,
)
from story_generation.cli import PRESET_BRIEFS
from story_generation.cli import main as cli_main
from web.schemas.story_drafts import StoryDraftContent


def _sample_brief(**overrides: Any) -> StoryBriefContract:
    data = dict(PRESET_BRIEFS["premiere_rescue"])
    data.update(overrides)
    return StoryBriefContract.model_validate(data)


class _FakeStoryProviderClient:
    """ProviderChatClient stub returning DeterministicStoryGenerationModel JSON over LiveLLMAdapter."""

    def __init__(self) -> None:
        self._offline = DeterministicStoryGenerationModel()
        self.seen_contracts: list[NegotiatedResponseContract] = []
        self.seen_messages: list[list[dict[str, Any]]] = []

    def complete(
        self,
        *,
        model: str,
        messages: Sequence[Mapping[str, Any]],
        tools: Sequence[Mapping[str, Any]],
        timeout_seconds: float,
        response_contract: NegotiatedResponseContract | None = None,
        **kwargs: Any,
    ) -> ProviderCompletion:
        assert response_contract is not None
        self.seen_contracts.append(response_contract)
        self.seen_messages.append([dict(m) for m in messages])
        user_payload = json.loads(str(messages[-1]["content"]))
        stage_to_format = {
            "stage_1_concept_search": STORY_CONCEPT_SEARCH_V1,
            "stage_2_blueprint": STORY_BLUEPRINT_V1,
            "stage_3_scene_script": STORY_SCENE_SCRIPT_V1,
        }
        response_format = stage_to_format[user_payload["stage"]]

        from agents.models import AgentPrompt
        from story_generation.prompts import (
            _STORY_AUTHORING_CHARACTER_VIEW,
            _STORY_AUTHORING_RUNTIME_VIEW,
        )

        dummy_prompt = AgentPrompt(
            system_contract="",
            character=_STORY_AUTHORING_CHARACTER_VIEW,
            runtime=_STORY_AUTHORING_RUNTIME_VIEW,
            messages=(),
            available_tools=(),
            session_id="test",
            turn_number=1,
            response_format=response_format,
            authoring_payload=user_payload,
        )
        turn = self._offline.generate(dummy_prompt)
        return ProviderCompletion(
            text=turn.text,
            tool_calls=(),
            finish_reason="stop",
            usage=ModelUsage(input_tokens=500, output_tokens=300, total_tokens=800),
            request_id="req_story_fake_001",
            http_status=200,
        )


def test_brief_rejects_overlapping_cast_and_forbidden_ids() -> None:
    with pytest.raises(ValidationError, match="both featured and support"):
        _sample_brief(
            featured_character_ids=["char_launch_003"],
            support_character_ids=["char_launch_003"],
        )

    with pytest.raises(ValidationError, match="both active and forbidden"):
        _sample_brief(
            featured_character_ids=["char_launch_003"],
            forbidden_character_ids=["char_launch_003"],
        )


def test_context_assembler_projects_canon_and_fails_closed_on_unknown_ids() -> None:
    assembler = StoryPlanningContextAssembler()
    brief = _sample_brief()
    context = assembler.assemble(brief)

    assert context.city_and_district["city_id"] == "city_linzhou"
    assert "新河区" in context.city_and_district["district_canon"]
    assert any("RULE-003" in rule for rule in context.ability_rules)
    assert isinstance(context.anomaly_rules, tuple)
    if context.anomaly_rules:
        assert any("RULE-025" in rule for rule in context.anomaly_rules)
    assert any("AUTHORING-GUIDELINE-001" in item for item in context.authoring_freedom)
    assert context.player_protagonist is not None
    assert context.player_protagonist["weapon"]["name"] == "无名之鞘"

    cast_ids = [entry["id"] for entry in context.cast_profiles]
    assert cast_ids == ["char_launch_003", "char_launch_002", "char_launch_001"]
    assert [entry["id"] for entry in context.forbidden_characters] == [
        "char_launch_004",
        "char_launch_005",
    ]
    # Tang Qi (char_launch_001) appears in story_after_the_show_001 and story_zero_exit_prologue_001.
    prior_ids = {anchor["story_id"] for anchor in context.prior_story_anchors}
    assert "story_after_the_show_001" in prior_ids
    assert len(context.context_fingerprint) == 16
    assert assembler.assemble(brief).context_fingerprint == context.context_fingerprint

    with pytest.raises(StoryGenerationError) as missing_char:
        assembler.assemble(_sample_brief(featured_character_ids=["char_does_not_exist"]))
    assert missing_char.value.code == "UNKNOWN_CANON_CHARACTER"

    with pytest.raises(StoryGenerationError) as missing_faction:
        assembler.assemble(_sample_brief(faction_ids=["faction_999"]))
    assert missing_faction.value.code == "UNKNOWN_CANON_FACTION"


def test_full_offline_pipeline_exports_valid_studio_draft_and_markdown() -> None:
    brief = _sample_brief(target_scene_count=4)
    workflow = StoryGenerationV1Workflow(DeterministicStoryGenerationModel())

    package = workflow.run_full_pipeline(brief, selected_concept_id="dir_2")

    assert package.canon_status == "non_canon_draft"
    assert len(package.concept_search.concepts) == 3
    assert package.selected_concept_id == "dir_2"
    assert package.blueprint.source_concept_id == "dir_2"
    assert package.blueprint.anomaly_mechanic is not None
    assert len(package.scene_scripts) == 4
    assert len(package.stage_audit_summaries) == 6  # 1 search + 1 blueprint + 4 scenes

    # Must conform strictly to Studio /stories StoryDraftContent contract.
    studio_payload = package.to_studio_draft_payload()
    validated = StoryDraftContent.model_validate(studio_payload)
    assert validated.title == package.blueprint.title
    assert len(validated.scenes) == 4
    assert "char_launch_003" in validated.reference_ids

    markdown = package.to_markdown()
    assert markdown.startswith(f"# {package.blueprint.title}\n\n> 剧情草稿 · 非 Canon")
    assert "## 第 1 场" in markdown
    assert "## 第 4 场" in markdown
    assert "【玩家抉择】" in markdown
    assert "【偏置/战斗介入】" in markdown


def test_workflow_enforces_forbidden_cast_and_playable_scene_guards() -> None:
    brief = _sample_brief(target_scene_count=2)
    offline = DeterministicStoryGenerationModel()
    workflow = StoryGenerationV1Workflow(offline)
    context = workflow.assemble_context(brief)
    concepts, _ = workflow.run_concept_search(brief, context=context)
    selected = concepts.concepts[0]

    # Inject a forbidden character into Stage 2 blueprint cast -> must fail closed.
    class _LeakingBlueprintModel:
        def generate(self, prompt: Any) -> ModelTurn:
            turn = offline.generate(prompt)
            data = dict(turn.structured_output or {})
            data["cast_roles"].append(
                {
                    "character_id": "char_launch_004",
                    "display_name": "余弦",
                    "is_temporary_npc": False,
                    "scene_motivation": "路过",
                    "voice_anchor": "随口一句",
                    "bias_usage_plan": "",
                }
            )
            return ModelTurn(text=json.dumps(data, ensure_ascii=False), structured_output=data)

    with pytest.raises(StoryGenerationError) as leaked_err:
        StoryGenerationV1Workflow(_LeakingBlueprintModel()).run_blueprint(
            brief, selected, context=context
        )
    assert leaked_err.value.code == "FORBIDDEN_CHARACTER_INCLUDED"

    # Inject a pure passive dialogue/prose scene with zero player interaction -> must fail closed.
    blueprint, _ = workflow.run_blueprint(brief, selected, context=context)

    class _PassiveSceneModel:
        def generate(self, prompt: Any) -> ModelTurn:
            data = {
                "schema_version": STORY_SCENE_SCRIPT_V1,
                "scene_id": "scene_01",
                "title": "纯聊天",
                "objective": "站着听",
                "blocks": [
                    {"kind": "stage_direction", "text": "风吹过街道。"},
                    {"kind": "dialogue", "speaker": "夜莺", "text": "今天天气真好。"},
                    {"kind": "dialogue", "speaker": "帕菲", "text": "是啊。"},
                    {"kind": "dialogue", "speaker": "夜莺", "text": "走吧。"},
                ],
                "continuity_handoff": "聊完离开。",
            }
            return ModelTurn(text=json.dumps(data, ensure_ascii=False), structured_output=data)

    with pytest.raises(StoryGenerationError) as passive_err:
        StoryGenerationV1Workflow(_PassiveSceneModel()).run_scene_script(
            brief, blueprint, "scene_01", context=context
        )
    assert passive_err.value.code == "SCENE_LACKS_PLAYER_INTERACTION"


def test_live_llm_adapter_supports_all_three_story_contracts() -> None:
    for contract_name in (STORY_CONCEPT_SEARCH_V1, STORY_BLUEPRINT_V1, STORY_SCENE_SCRIPT_V1):
        contract = response_contract_for(contract_name)
        assert contract.strict is True
        assert contract.json_schema is not None

    fake_client = _FakeStoryProviderClient()
    adapter = LiveLLMAdapter(
        fake_client,
        provider="openai",
        model="gpt-4.1",
        profile=resolve_provider_profile("openai", "gpt-4.1"),
        timeout_seconds=30.0,
        max_retries=0,
    )
    brief = _sample_brief(target_scene_count=2)
    workflow = StoryGenerationV1Workflow(adapter)
    package = workflow.run_full_pipeline(brief, selected_concept_id="dir_1")

    assert len(package.scene_scripts) == 2
    assert [c.name for c in fake_client.seen_contracts] == [
        STORY_CONCEPT_SEARCH_V1,
        STORY_BLUEPRINT_V1,
        STORY_SCENE_SCRIPT_V1,
        STORY_SCENE_SCRIPT_V1,
    ]
    assert all(c.mode.value in {"json_schema", "json_object"} for c in fake_client.seen_contracts)
    # In JSON Object fallback mode, LiveLLMAdapter must inject the authoritative JSON Schema.
    for contract, messages in zip(fake_client.seen_contracts, fake_client.seen_messages, strict=True):
        if contract.mode.value == "json_object":
            assert "Authoritative JSON Schema for the root response:" in str(messages[0]["content"])
    # Verify Stage 3 scene 2 received Scene 1's continuity_handoff.
    scene2_payload = json.loads(str(fake_client.seen_messages[-1][-1]["content"]))
    assert scene2_payload["prior_scene_handoff"] == package.scene_scripts[0].continuity_handoff


def test_cli_offline_concepts_and_full_export(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    concepts_dir = tmp_path / "concepts_only"
    exit_code = cli_main(
        ["--mode", "offline", "--stage", "concepts", "--preset", "nanzhan_audit", "--out-dir", str(concepts_dir)]
    )
    assert exit_code == 0
    assert (concepts_dir / "concepts.json").is_file()

    full_dir = tmp_path / "full_run"
    exit_code = cli_main(
        [
            "--mode",
            "offline",
            "--stage",
            "full",
            "--preset",
            "premiere_rescue",
            "--select",
            "dir_3",
            "--out-dir",
            str(full_dir),
        ]
    )
    assert exit_code == 0
    assert (full_dir / "package.json").is_file()
    assert (full_dir / "studio_draft.json").is_file()
    assert (full_dir / "script.md").is_file()
    draft_data = json.loads((full_dir / "studio_draft.json").read_text(encoding="utf-8"))
    StoryDraftContent.model_validate(draft_data)
    assert "Wrote package.json" in capsys.readouterr().out
