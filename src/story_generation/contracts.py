"""Closed contracts for Story Generation V1 (Brief -> Concepts -> Blueprint -> Scene Script).

Every generated payload is strictly non-Canon authoring data. Keeping authority
boundaries inside typed models lets stage prompts focus on playable game craft
instead of repeating defensive disclaimers inside fictional dialogue.
"""

from __future__ import annotations

import re
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

STORY_CONCEPT_SEARCH_V1: Literal["story_concept_search_v1"] = "story_concept_search_v1"
STORY_BLUEPRINT_V1: Literal["story_blueprint_v1"] = "story_blueprint_v1"
STORY_SCENE_SCRIPT_V1: Literal["story_scene_script_v1"] = "story_scene_script_v1"

QuestType = Literal[
    "main_story",
    "commission_side",
    "character_quest",
    "event_quest",
    "hub_daily",
]
ResolutionState = Literal[
    "defeated_only",
    "loop_broken",
    "dissolved",
    "dormant_or_paused",
    "unresolved",
]
ScriptBlockKind = Literal[
    "stage_direction",
    "dialogue",
    "player_choice",
    "gameplay_action",
    "combat_or_bias_trigger",
    "system_objective",
]

_SlugId = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}$")]
_NonEmpty = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class StoryGenerationError(ValueError):
    """Domain error emitted by Story Generation V1 validation or workflow stages."""

    def __init__(self, code: str, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class StoryBriefContract(_StrictModel):
    """Structured authoring brief that locks quest type, cast, gameplay and red lines upfront."""

    brief_id: _SlugId = "story_brief_001"
    title_hint: str | None = Field(default=None, max_length=80)
    quest_type: QuestType = "commission_side"
    premise_prompt: _NonEmpty = Field(max_length=2000)
    district_or_setting: _NonEmpty = Field(default="南栈街区", max_length=120)
    featured_character_ids: list[_NonEmpty] = Field(min_length=1, max_length=5)
    support_character_ids: list[_NonEmpty] = Field(default_factory=list, max_length=4)
    forbidden_character_ids: list[_NonEmpty] = Field(default_factory=list, max_length=20)
    faction_ids: list[_NonEmpty] = Field(default_factory=list, max_length=6)
    include_player_protagonist: bool = True
    require_anomaly: bool = True
    require_bias_mechanics: bool = True
    no_canon_ship_pairing: bool = True
    max_in_world_timespan: _NonEmpty = Field(default="同一连续现场或半天以内", max_length=120)
    target_scene_count: int = Field(default=4, ge=2, le=6)
    target_playtime_minutes: int = Field(default=8, ge=3, le=25)
    tone_keywords: list[_NonEmpty] = Field(
        default_factory=lambda: ["都市怪谈", "利落", "高互动"],
        max_length=8,
    )
    immutable_constraints: list[_NonEmpty] = Field(default_factory=list, max_length=12)
    custom_notes: str = Field(default="", max_length=1500)

    @model_validator(mode="after")
    def validate_cast_disjointness(self) -> StoryBriefContract:
        featured = set(self.featured_character_ids)
        support = set(self.support_character_ids)
        forbidden = set(self.forbidden_character_ids)
        if len(featured) != len(self.featured_character_ids):
            raise ValueError("featured_character_ids must not contain duplicates")
        if len(support) != len(self.support_character_ids):
            raise ValueError("support_character_ids must not contain duplicates")
        if featured & support:
            raise ValueError(
                f"characters cannot be both featured and support: {sorted(featured & support)}"
            )
        overlap_forbidden = (featured | support) & forbidden
        if overlap_forbidden:
            raise ValueError(
                f"characters cannot be both active and forbidden: {sorted(overlap_forbidden)}"
            )
        return self


class StoryConceptCandidateV1(_StrictModel):
    """Stage 1 candidate: one structurally distinct quest direction before any dialogue is written."""

    concept_id: _SlugId
    working_title: _NonEmpty = Field(max_length=60)
    hook: _NonEmpty = Field(max_length=320)
    central_conflict: _NonEmpty = Field(max_length=360)
    anomaly_rule: str = Field(default="", max_length=420)
    bias_gameplay_hook: str = Field(default="", max_length=420)
    player_core_verb: _NonEmpty = Field(max_length=260)
    character_friction: _NonEmpty = Field(max_length=360)
    ending_payoff: _NonEmpty = Field(max_length=320)
    differentiation_axis: _NonEmpty = Field(max_length=240)


class StoryConceptSearchIRV1(_StrictModel):
    """Stage 1 output: 2-3 genuinely different playable quest directions."""

    schema_version: Literal["story_concept_search_v1"] = STORY_CONCEPT_SEARCH_V1
    concepts: list[StoryConceptCandidateV1] = Field(min_length=2, max_length=3)

    @model_validator(mode="after")
    def validate_unique_concepts(self) -> StoryConceptSearchIRV1:
        ids = [item.concept_id for item in self.concepts]
        if len(set(ids)) != len(ids):
            raise ValueError("concept_id values must be unique")
        return self


class BlueprintCastEntry(_StrictModel):
    character_id: _NonEmpty = Field(max_length=80)
    display_name: _NonEmpty = Field(max_length=60)
    is_temporary_npc: bool = False
    scene_motivation: _NonEmpty = Field(max_length=260)
    voice_anchor: _NonEmpty = Field(max_length=220)
    bias_usage_plan: str = Field(default="", max_length=300)


class BlueprintAnomalyMechanic(_StrictModel):
    working_name: _NonEmpty = Field(max_length=80)
    anchor_carrier: _NonEmpty = Field(max_length=260)
    trigger_loop: _NonEmpty = Field(max_length=360)
    misleading_appearance: _NonEmpty = Field(max_length=300)
    counterplay_and_break_condition: _NonEmpty = Field(max_length=380)
    resolution_state: ResolutionState = "loop_broken"


class KnowledgeMatrixEntry(_StrictModel):
    """Who knows what, who misreads what, and who is strictly kept in the dark."""

    holder_name: _NonEmpty = Field(max_length=60)
    knows_at_start: list[_NonEmpty] = Field(default_factory=list, max_length=6)
    hidden_or_misbelieves: list[_NonEmpty] = Field(default_factory=list, max_length=6)
    learns_in_scene_id: str | None = Field(default=None, max_length=64)
    must_not_know: list[_NonEmpty] = Field(default_factory=list, max_length=6)


class BlueprintSceneBeat(_StrictModel):
    scene_id: _SlugId
    title: _NonEmpty = Field(max_length=80)
    objective: _NonEmpty = Field(max_length=240)
    location: _NonEmpty = Field(max_length=120)
    present_characters: list[_NonEmpty] = Field(min_length=1, max_length=8)
    entering_state: _NonEmpty = Field(max_length=280)
    conflict_turn: _NonEmpty = Field(max_length=360)
    player_interaction: _NonEmpty = Field(max_length=360)
    failure_or_retry_beat: str | None = Field(default=None, max_length=260)
    exiting_state: _NonEmpty = Field(max_length=280)


class StoryBlueprintIRV1(_StrictModel):
    """Stage 2 output: frozen structural spine, anomaly rules, and knowledge matrix."""

    schema_version: Literal["story_blueprint_v1"] = STORY_BLUEPRINT_V1
    source_concept_id: _SlugId
    title: _NonEmpty = Field(max_length=80)
    logline: _NonEmpty = Field(max_length=320)
    setting_and_time: _NonEmpty = Field(max_length=220)
    cast_roles: list[BlueprintCastEntry] = Field(min_length=2, max_length=10)
    anomaly_mechanic: BlueprintAnomalyMechanic | None = None
    knowledge_matrix: list[KnowledgeMatrixEntry] = Field(min_length=2, max_length=10)
    scenes: list[BlueprintSceneBeat] = Field(min_length=2, max_length=6)
    temporary_inventions: list[_NonEmpty] = Field(default_factory=list, max_length=20)

    @model_validator(mode="after")
    def validate_scene_references(self) -> StoryBlueprintIRV1:
        scene_ids = [scene.scene_id for scene in self.scenes]
        if len(set(scene_ids)) != len(scene_ids):
            raise ValueError("scene_id values must be unique")
        valid_ids = set(scene_ids)
        for entry in self.knowledge_matrix:
            if entry.learns_in_scene_id is not None and entry.learns_in_scene_id not in valid_ids:
                raise ValueError(
                    f"knowledge_matrix references unknown scene_id '{entry.learns_in_scene_id}'"
                )
        return self


class PlayerChoiceOptionV1(_StrictModel):
    label: _NonEmpty = Field(max_length=80)
    player_line: _NonEmpty = Field(max_length=260)
    immediate_reaction: _NonEmpty = Field(max_length=360)
    consequence_note: str = Field(default="", max_length=200)


class ScriptBlockV1(_StrictModel):
    """One atomic beat inside a playable game scene script."""

    kind: ScriptBlockKind
    speaker: str | None = Field(default=None, max_length=60)
    delivery: str | None = Field(default=None, max_length=40)
    text: str = Field(default="", max_length=1200)
    choices: list[PlayerChoiceOptionV1] = Field(default_factory=list, max_length=4)
    retry_hint: str | None = Field(default=None, max_length=260)

    @model_validator(mode="after")
    def validate_block_shape(self) -> ScriptBlockV1:
        if self.kind == "dialogue":
            if not self.speaker or not self.speaker.strip():
                raise ValueError("dialogue block requires speaker")
            if not self.text or not self.text.strip():
                raise ValueError("dialogue block requires text")
        elif self.kind == "player_choice":
            if len(self.choices) < 2:
                raise ValueError("player_choice block requires at least 2 options")
        else:
            if not self.text or not self.text.strip():
                raise ValueError(f"{self.kind} block requires non-empty text")
        return self


class StorySceneScriptIRV1(_StrictModel):
    """Stage 3 output: one playable scene script bound to a frozen blueprint scene."""

    schema_version: Literal["story_scene_script_v1"] = STORY_SCENE_SCRIPT_V1
    scene_id: _SlugId
    title: _NonEmpty = Field(max_length=80)
    objective: _NonEmpty = Field(max_length=240)
    blocks: list[ScriptBlockV1] = Field(min_length=4, max_length=80)
    continuity_handoff: _NonEmpty = Field(max_length=360)

    def render_script_text(self) -> str:
        """Render typed blocks into crisp playable-script Markdown body for Studio editing."""

        chunks: list[str] = []
        for block in self.blocks:
            if block.kind == "stage_direction":
                chunks.append(f"【{block.text}】")
            elif block.kind == "system_objective":
                chunks.append(f"【目标更新】{block.text}")
            elif block.kind == "gameplay_action":
                line = f"【交互操作】{block.text}"
                if block.retry_hint:
                    line += f"\n【失败/重试】{block.retry_hint}"
                chunks.append(line)
            elif block.kind == "combat_or_bias_trigger":
                line = f"【偏置/战斗介入】{block.text}"
                if block.retry_hint:
                    line += f"\n【失手/重试】{block.retry_hint}"
                chunks.append(line)
            elif block.kind == "dialogue":
                tag = f"〔{block.delivery}〕" if block.delivery else ""
                chunks.append(f"**{block.speaker}{tag}**　{block.text}")
            elif block.kind == "player_choice":
                lines: list[str] = []
                if block.text.strip():
                    lines.append(f"【玩家抉择】{block.text.strip()}")
                else:
                    lines.append("【玩家抉择】")
                for idx, choice in enumerate(block.choices, start=1):
                    lines.append(f"- 选项 {idx}（{choice.label}）：**玩家**　{choice.player_line}")
                    lines.append(f"  - 回应：{choice.immediate_reaction}")
                    if choice.consequence_note:
                        lines.append(f"  - 影响：{choice.consequence_note}")
                chunks.append("\n".join(lines))
        return "\n\n".join(chunks)


class StoryDraftPackageV1(_StrictModel):
    """Complete non-Canon result of one 3-stage Story Generation V1 run."""

    schema_version: Literal["story_draft_package_v1"] = "story_draft_package_v1"
    canon_status: Literal["non_canon_draft"] = "non_canon_draft"
    brief: StoryBriefContract
    context_fingerprint: _NonEmpty
    reference_ids: list[_NonEmpty] = Field(default_factory=list)
    concept_search: StoryConceptSearchIRV1
    selected_concept_id: _SlugId
    blueprint: StoryBlueprintIRV1
    scene_scripts: list[StorySceneScriptIRV1] = Field(min_length=2, max_length=6)
    stage_audit_summaries: list[dict[str, Any]] = Field(default_factory=list)

    def to_studio_draft_payload(self) -> dict[str, Any]:
        """Convert to the exact ``StoryDraftContent`` shape accepted by Studio `/stories`."""

        brief_lines = [
            f"{self.blueprint.logline}",
            f"场域与时间：{self.blueprint.setting_and_time}",
        ]
        if self.blueprint.anomaly_mechanic is not None:
            brief_lines.append(
                f"核心异象：{self.blueprint.anomaly_mechanic.working_name} — "
                f"{self.blueprint.anomaly_mechanic.trigger_loop}"
            )
        if self.blueprint.temporary_inventions:
            brief_lines.append(
                "本稿临时虚构（非 Canon）：" + "、".join(self.blueprint.temporary_inventions)
            )
        return {
            "title": self.blueprint.title,
            "brief": "\n".join(brief_lines),
            "reference_ids": list(self.reference_ids),
            "scenes": [
                {
                    "id": scene.scene_id,
                    "title": scene.title,
                    "objective": scene.objective,
                    "script": scene.render_script_text(),
                }
                for scene in self.scene_scripts
            ],
        }

    def to_markdown(self) -> str:
        """Render Studio-compatible Markdown (round-trippable by ``importStoryMarkdown``)."""

        payload = self.to_studio_draft_payload()
        brief_quoted = "> 梗概：" + payload["brief"].replace("\n", "\n> ")
        blocks = [
            f"# {payload['title']}",
            "> 剧情草稿 · 非 Canon",
            brief_quoted,
        ]
        for idx, scene in enumerate(payload["scenes"], start=1):
            escaped_script = re.sub(
                r"^(\\*##(?:[ \t　]|$))",
                r"\\\1",
                scene["script"],
                flags=re.MULTILINE,
            )
            obj_quoted = "> 任务目标：" + scene["objective"].replace("\n", "\n> ")
            blocks.append(f"## 第 {idx} 场　{scene['title']}")
            blocks.append(obj_quoted)
            blocks.append(escaped_script)
        return "\n\n".join(blocks) + "\n"
