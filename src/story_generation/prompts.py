"""Game-director prompts for Story Generation V1.

Design goal: punchy, playable urban-fantasy action-RPG scripts with real player
agency, sharp character voices, and load-bearing anomaly/bias mechanics — zero
bureaucratic disclaimers, zero HR-handbook dialogue, zero forced canon ships.
"""

from __future__ import annotations

from typing import Any

from agents.models import AgentPrompt, ConversationMessage, NpcCharacterView, NpcRuntimeView

from .context import StoryPlanningContext
from .contracts import (
    STORY_BLUEPRINT_V1,
    STORY_CONCEPT_SEARCH_V1,
    STORY_SCENE_SCRIPT_V1,
    BlueprintSceneBeat,
    StoryBlueprintIRV1,
    StoryBriefContract,
    StoryConceptCandidateV1,
)

# Synthetic read-only views satisfy AgentPrompt without carrying NPC chat state.
_STORY_AUTHORING_CHARACTER_VIEW = NpcCharacterView(
    character_id="story_generation_director",
    display_name="Story Generation Director",
    occupation="Game Narrative Director",
    surface_traits=(),
    values=(),
    knowledge_style="authoring",
    speech_style="direct",
    communication_habits=(),
    default_information_behavior="non_canon_authoring",
    public_address="Director",
)
_STORY_AUTHORING_RUNTIME_VIEW = NpcRuntimeView(
    story_id="story_generation_v1",
    story_title="Story Generation V1",
    participation_role=None,
    active_case_ids=(),
    active_incident_ids=(),
)


def _brief_rules_block(brief: StoryBriefContract) -> list[str]:
    lines = [
        f"- 任务类型：{brief.quest_type}（必须写成可游玩的二游任务剧本，绝不写成文艺散文或小说）",
        f"- 场域与时间上限：{brief.district_or_setting}；{brief.max_in_world_timespan}",
        f"- 体量目标：{brief.target_scene_count} 场，预计实机游玩约 {brief.target_playtime_minutes} 分钟",
        f"- 风格基调：{'、'.join(brief.tone_keywords)}",
    ]
    if brief.include_player_protagonist:
        lines.append(
            "- 玩家主体性：玩家协理人必须在场并承担核心决策/核对/动作，绝不当旁观摄像头。"
        )
    if brief.require_anomaly:
        lines.append(
            "- 异象硬要求：异象必须是核心冲突与玩法机关本身（有明确载体、触发闭环、误导表象与破局/断环条件），不能当背景板。"
        )
    if brief.require_bias_mechanics:
        lines.append(
            "- 偏置硬要求：核心角色的个人偏置必须按其真实规则与限制直接介入破局；正是限制本身制造张力。"
        )
    if brief.no_canon_ship_pairing:
        lines.append(
            "- 二游关系红线：严禁写角色间官配/恋爱暧昧/私定终身；角色关系靠立场摩擦、利益交换、职业尊严和并肩脱险发光。"
        )
    if brief.immutable_constraints:
        lines.append("- 不可改动的约束：" + "；".join(brief.immutable_constraints))
    return lines


CONCEPT_SEARCH_SYSTEM_CONTRACT = """你是都市奇幻动作二游《沿街》的主笔叙事策划。
现在处于【Stage 1：任务方向发散】，目标是在写任何台词之前，先拿出 3 个结构完全不同的高张力任务方案供主创挑选。

写作心法（直接照做，不要写防御性废话）：
1. 开场 30 秒就要见钩子：直接从现场异常、错位委托或角色当场撞车切入，不要铺垫寒暄、不要日常流水账。
2. 异象和偏置是玩法承重墙：写清异象怎么运作、为什么普通办法行不通、角色偏置（在各自限制内）和玩家行动怎么联手掀翻局面。
3. 三个方向必须真正不同：分别改变“核心玩法动词、异象形态、冲突切口与情绪落点”，绝不是同一个故事换壳。
4. 角色要有锋芒与私心：每个登场角色带着自己的盘算、脾气和盲点上场，用具体摩擦推进戏，不端水、不讲大道理、不强组官配。
5. 遵守给定 Canon 规则与角色能力边界，但不要让角色像合规审查员一样满嘴免责声明；AUTHORING-GUIDELINE-001 允许在规则内大胆做出有视觉冲击力和超现实感的演出。

输出严格符合 story_concept_search_v1 JSON Schema。"""


BLUEPRINT_SYSTEM_CONTRACT = """你是都市奇幻动作二游《沿街》的叙事架构师。
现在处于【Stage 2：冻结剧情骨架与信息架构】，你要把选定的方向展开为一份可直接交由分场编剧施工的硬核蓝图。

施工标准：
1. 三件套必须咬合：
   - 异象因果链（载体 → 触发闭环 → 误导表象 → 反制与断环条件）；
   - 人物知情矩阵（谁一开始知道什么、误判了什么、在哪一场才发现真相、哪些事全程不该知道——彻底杜绝角色降智或全知上帝视角）；
   - 分场节拍表（每场必须有清晰入场状态、中途转折、玩家亲手做的交互/抉择/战斗点，以及出场状态变化）。
2. 每场都要“好玩”：明确玩家这一场到底按什么键、核对哪两条矛盾线索、怎么触发同伴偏置、选错或失手有什么短而痛快的反馈。
3. 人物声音锚点要尖锐具体（如“先报条件再动手、嫌弃但不撤退”），不要写“冷静理智、善良负责”这种废话标签。
4. 新编的临时场馆、一次性路人 NPC、临时物件列进 temporary_inventions，正文里放开写，别在剧情里自贬“这只是非正式草稿”。

输出严格符合 story_blueprint_v1 JSON Schema。"""


SCENE_SCRIPT_SYSTEM_CONTRACT = """你是都市奇幻动作二游《沿街》的实机剧本编剧。
现在处于【Stage 3：单场实机剧本写作】，只写当前指定的这一场，严格承接冻结蓝图和上一场的衔接状态。

台词与演出铁律（决定这场戏好不好看）：
1. 写游戏实机剧本，绝不写小说：禁止大段心理独白、风景抒情和“他心中暗想”；一切情绪通过动作、停顿、打断、反问和镜头调度表现。
2. 拒绝“AI 防御性腔调”：
   - 禁止角色替作者宣读世界观免责声明（不要动辄说“根据合法流程我无权确认”“这只是暂时停止无法证明消解”这类官僚话术）；
   - 禁止 AI 鸡汤金句、强行升华、人人互相理解握手言和的端水收尾；
   - 角色说话要短、准、带刺或带个人习惯，遮住名字也能分清是谁在开口。
3. 玩家必须一直在局中：合理穿插 dialogue、stage_direction、gameplay_action、combat_or_bias_trigger 和至少 1 处有实质反应差别的 player_choice（选项不是两句同义复读，NPC 要对玩家不同选择给出不同锋芒的回应）。
4. 偏置和异象演出要有画面感与实机节奏：明确什么时候切操作、什么时候触发偏置、失手怎么重试，且严守角色能力边界（不越界、不让主角复制他人偏置）。
5. 严格遵守知情矩阵：角色绝不说出本场尚未获知或 must_not_know 的信息。

输出严格符合 story_scene_script_v1 JSON Schema。"""


def build_concept_search_prompt(
    *,
    brief: StoryBriefContract,
    context: StoryPlanningContext,
    session_id: str,
    max_output_tokens: int = 4096,
) -> AgentPrompt:
    payload: dict[str, Any] = {
        "stage": "stage_1_concept_search",
        "brief": brief.model_dump(mode="json"),
        "hard_brief_requirements": _brief_rules_block(brief),
        "canon_context": context.to_prompt_payload(),
        "output_instruction": (
            "产出 3 个结构、玩法动词与异象机制各不相同的任务方向（concept_id 用 dir_1 / dir_2 / dir_3）。"
            "每个方向直接写清开场钩子、核心冲突、异象规则、偏置玩法、玩家动作、人物摩擦与结局落点。"
        ),
    }
    return AgentPrompt(
        system_contract=CONCEPT_SEARCH_SYSTEM_CONTRACT,
        character=_STORY_AUTHORING_CHARACTER_VIEW,
        runtime=_STORY_AUTHORING_RUNTIME_VIEW,
        messages=(ConversationMessage("user", "请基于给定约束单与 Canon 资料生成 3 个差异化任务方向。"),),
        available_tools=(),
        session_id=session_id,
        turn_number=1,
        response_format=STORY_CONCEPT_SEARCH_V1,
        invocation_purpose="story_generation_concept_search",
        max_output_tokens=max_output_tokens,
        authoring_payload=payload,
    )


def build_blueprint_prompt(
    *,
    brief: StoryBriefContract,
    context: StoryPlanningContext,
    selected_concept: StoryConceptCandidateV1,
    session_id: str,
    human_feedback: str | None = None,
    max_output_tokens: int = 6144,
) -> AgentPrompt:
    payload: dict[str, Any] = {
        "stage": "stage_2_blueprint",
        "brief": brief.model_dump(mode="json"),
        "hard_brief_requirements": _brief_rules_block(brief),
        "selected_concept": selected_concept.model_dump(mode="json"),
        "canon_context": context.to_prompt_payload(),
        "output_instruction": (
            f"严格按选定方向 `{selected_concept.concept_id}` 展开为 {brief.target_scene_count} 场完整蓝图"
            "（scene_id 使用 scene_01, scene_02, ...）。"
            "必须锁定异象机制、人物知情矩阵与每场玩家交互点。"
        ),
    }
    if human_feedback and human_feedback.strip():
        payload["director_revision_notes"] = human_feedback.strip()
    return AgentPrompt(
        system_contract=BLUEPRINT_SYSTEM_CONTRACT,
        character=_STORY_AUTHORING_CHARACTER_VIEW,
        runtime=_STORY_AUTHORING_RUNTIME_VIEW,
        messages=(ConversationMessage("user", "请基于选定方向冻结分场蓝图、异象机制与人物知情矩阵。"),),
        available_tools=(),
        session_id=session_id,
        turn_number=2,
        response_format=STORY_BLUEPRINT_V1,
        invocation_purpose="story_generation_blueprint",
        max_output_tokens=max_output_tokens,
        authoring_payload=payload,
    )


def build_scene_script_prompt(
    *,
    brief: StoryBriefContract,
    context: StoryPlanningContext,
    blueprint: StoryBlueprintIRV1,
    scene: BlueprintSceneBeat,
    scene_index: int,
    session_id: str,
    prior_handoff: str | None = None,
    human_feedback: str | None = None,
    max_output_tokens: int = 6144,
) -> AgentPrompt:
    scene_outline_overview = [
        {
            "scene_id": item.scene_id,
            "title": item.title,
            "objective": item.objective,
            "is_current": item.scene_id == scene.scene_id,
        }
        for item in blueprint.scenes
    ]
    payload: dict[str, Any] = {
        "stage": "stage_3_scene_script",
        "scene_position": f"第 {scene_index + 1} 场 / 共 {len(blueprint.scenes)} 场",
        "brief_red_lines": _brief_rules_block(brief),
        "story_title": blueprint.title,
        "logline": blueprint.logline,
        "setting_and_time": blueprint.setting_and_time,
        "cast_roles": [entry.model_dump(mode="json") for entry in blueprint.cast_roles],
        "anomaly_mechanic": (
            blueprint.anomaly_mechanic.model_dump(mode="json")
            if blueprint.anomaly_mechanic is not None
            else None
        ),
        "knowledge_matrix": [entry.model_dump(mode="json") for entry in blueprint.knowledge_matrix],
        "all_scenes_overview": scene_outline_overview,
        "target_scene_blueprint": scene.model_dump(mode="json"),
        "prior_scene_handoff": prior_handoff or "本场为任务开场，直接切入现场。",
        "canon_context": context.to_prompt_payload(),
        "output_instruction": (
            f"只写出 `{scene.scene_id}`（{scene.title}）的完整实机剧本块（blocks）。"
            "保持台词锋利简短、演出指令有镜头感、至少包含 1 个 player_choice 和本场规定的实机操作/偏置触发。"
            "末尾用 continuity_handoff 写清本场结束时的物理站位、道具与情绪状态，供下一场无缝承接。"
        ),
    }
    if human_feedback and human_feedback.strip():
        payload["director_scene_notes"] = human_feedback.strip()
    return AgentPrompt(
        system_contract=SCENE_SCRIPT_SYSTEM_CONTRACT,
        character=_STORY_AUTHORING_CHARACTER_VIEW,
        runtime=_STORY_AUTHORING_RUNTIME_VIEW,
        messages=(ConversationMessage("user", f"请编写 {scene.scene_id}《{scene.title}》的实机剧本。"),),
        available_tools=(),
        session_id=session_id,
        turn_number=3 + scene_index,
        response_format=STORY_SCENE_SCRIPT_V1,
        invocation_purpose=f"story_generation_scene_{scene.scene_id}",
        max_output_tokens=max_output_tokens,
        authoring_payload=payload,
    )
