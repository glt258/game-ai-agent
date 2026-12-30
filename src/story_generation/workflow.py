"""Three-stage Story Generation V1 workflow and offline deterministic fixture model.

Stages:
  1. ``run_concept_search``: generate 3 structurally distinct playable quest directions.
  2. ``run_blueprint``: freeze anomaly rules, knowledge matrix, and scene beats.
  3. ``run_scene_script``: write one scene at a time with playable hooks and handoff.

All outputs are explicitly non-Canon drafts. Humans can stop after Stage 1 or
Stage 2, revise, pick a direction, or regenerate a single scene without redoing
the whole script.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

from pydantic import ValidationError

from agents.model_protocol import AgentModel
from agents.models import AgentPrompt, ModelInvocationAudit, ModelTurn

from .context import StoryPlanningContext, StoryPlanningContextAssembler
from .contracts import (
    STORY_BLUEPRINT_V1,
    STORY_CONCEPT_SEARCH_V1,
    STORY_SCENE_SCRIPT_V1,
    BlueprintAnomalyMechanic,
    BlueprintCastEntry,
    BlueprintSceneBeat,
    KnowledgeMatrixEntry,
    PlayerChoiceOptionV1,
    ScriptBlockV1,
    StoryBlueprintIRV1,
    StoryBriefContract,
    StoryConceptCandidateV1,
    StoryConceptSearchIRV1,
    StoryDraftPackageV1,
    StoryGenerationError,
    StorySceneScriptIRV1,
)
from .prompts import (
    build_blueprint_prompt,
    build_concept_search_prompt,
    build_scene_script_prompt,
)

_PLAYABLE_BLOCK_KINDS = frozenset(
    {"player_choice", "gameplay_action", "combat_or_bias_trigger"}
)


def _extract_structured_payload(turn: ModelTurn, stage_label: str) -> dict[str, Any]:
    if isinstance(turn.structured_output, Mapping):
        return dict(turn.structured_output)
    if turn.text and turn.text.strip():
        try:
            parsed = json.loads(turn.text)
        except json.JSONDecodeError as error:
            raise StoryGenerationError(
                "STAGE_RESPONSE_NOT_JSON",
                f"{stage_label} did not return valid JSON object",
                details={"stage": stage_label},
            ) from error
        if isinstance(parsed, Mapping):
            return dict(parsed)
    raise StoryGenerationError(
        "STAGE_RESPONSE_EMPTY",
        f"{stage_label} returned no structured JSON payload",
        details={"stage": stage_label},
    )


def _audit_summary(stage: str, invocation: ModelInvocationAudit | None) -> dict[str, Any]:
    if invocation is None:
        return {"stage": stage, "provider": "deterministic", "model": "offline", "outcome": "ok"}
    usage = invocation.usage
    return {
        "stage": stage,
        "provider": invocation.provider,
        "model": invocation.model,
        "outcome": invocation.outcome,
        "latency_ms": round(invocation.latency_ms, 1),
        "finish_reason": invocation.finish_reason,
        "input_tokens": usage.input_tokens if usage else None,
        "output_tokens": usage.output_tokens if usage else None,
        "cached_input_tokens": usage.cached_input_tokens if usage else None,
    }


@dataclass(frozen=True)
class StageResult:
    stage: str
    payload: Any
    invocation: ModelInvocationAudit | None


class StoryGenerationV1Workflow:
    """Orchestrate Canon context assembly and the 3-stage Story Generation V1 pipeline."""

    def __init__(
        self,
        model: AgentModel,
        *,
        context_assembler: StoryPlanningContextAssembler | None = None,
    ) -> None:
        self.model = model
        self.context_assembler = context_assembler or StoryPlanningContextAssembler()

    def assemble_context(self, brief: StoryBriefContract) -> StoryPlanningContext:
        return self.context_assembler.assemble(brief)

    def run_concept_search(
        self,
        brief: StoryBriefContract,
        *,
        context: StoryPlanningContext | None = None,
        session_id: str | None = None,
        max_output_tokens: int = 4096,
    ) -> tuple[StoryConceptSearchIRV1, ModelInvocationAudit | None]:
        resolved_context = context or self.assemble_context(brief)
        prompt = build_concept_search_prompt(
            brief=brief,
            context=resolved_context,
            session_id=session_id or f"story_v1_{uuid4().hex[:10]}",
            max_output_tokens=max_output_tokens,
        )
        turn = self.model.generate(prompt)
        raw = _extract_structured_payload(turn, STORY_CONCEPT_SEARCH_V1)
        try:
            parsed = StoryConceptSearchIRV1.model_validate(raw)
        except ValidationError as error:
            raise StoryGenerationError(
                "CONCEPT_SEARCH_SCHEMA_INVALID",
                f"Stage 1 concept search output failed validation: {error.errors()[0]['msg']}",
                details={"errors": error.errors()},
            ) from error

        if brief.require_anomaly:
            missing_anomaly = [c.concept_id for c in parsed.concepts if not c.anomaly_rule.strip()]
            if missing_anomaly:
                raise StoryGenerationError(
                    "CONCEPT_MISSING_ANOMALY_RULE",
                    f"Brief requires anomaly rules, missing in concepts: {missing_anomaly}",
                    details={"concept_ids": missing_anomaly},
                )
        if brief.require_bias_mechanics:
            missing_bias = [c.concept_id for c in parsed.concepts if not c.bias_gameplay_hook.strip()]
            if missing_bias:
                raise StoryGenerationError(
                    "CONCEPT_MISSING_BIAS_HOOK",
                    f"Brief requires bias mechanics, missing in concepts: {missing_bias}",
                    details={"concept_ids": missing_bias},
                )
        return parsed, turn.invocation

    def run_blueprint(
        self,
        brief: StoryBriefContract,
        selected_concept: StoryConceptCandidateV1,
        *,
        context: StoryPlanningContext | None = None,
        human_feedback: str | None = None,
        session_id: str | None = None,
        max_output_tokens: int = 6144,
    ) -> tuple[StoryBlueprintIRV1, ModelInvocationAudit | None]:
        resolved_context = context or self.assemble_context(brief)
        prompt = build_blueprint_prompt(
            brief=brief,
            context=resolved_context,
            selected_concept=selected_concept,
            session_id=session_id or f"story_v1_{uuid4().hex[:10]}",
            human_feedback=human_feedback,
            max_output_tokens=max_output_tokens,
        )
        turn = self.model.generate(prompt)
        raw = _extract_structured_payload(turn, STORY_BLUEPRINT_V1)
        try:
            blueprint = StoryBlueprintIRV1.model_validate(raw)
        except ValidationError as error:
            raise StoryGenerationError(
                "BLUEPRINT_SCHEMA_INVALID",
                f"Stage 2 blueprint output failed validation: {error.errors()[0]['msg']}",
                details={"errors": error.errors()},
            ) from error

        if blueprint.source_concept_id != selected_concept.concept_id:
            raise StoryGenerationError(
                "BLUEPRINT_CONCEPT_MISMATCH",
                f"Blueprint source_concept_id '{blueprint.source_concept_id}' does not match "
                f"selected concept '{selected_concept.concept_id}'",
            )
        if brief.require_anomaly and blueprint.anomaly_mechanic is None:
            raise StoryGenerationError(
                "BLUEPRINT_MISSING_ANOMALY",
                "Brief requires an anomaly mechanic, but blueprint.anomaly_mechanic is null",
            )
        forbidden_ids = set(brief.forbidden_character_ids)
        forbidden_names = {entry["display_name"] for entry in resolved_context.forbidden_characters}
        leaked = [
            entry.character_id
            for entry in blueprint.cast_roles
            if entry.character_id in forbidden_ids or entry.display_name in forbidden_names
        ]
        if leaked:
            raise StoryGenerationError(
                "FORBIDDEN_CHARACTER_INCLUDED",
                f"Blueprint included forbidden character(s): {leaked}",
                details={"forbidden_cast": leaked},
            )
        return blueprint, turn.invocation

    def run_scene_script(
        self,
        brief: StoryBriefContract,
        blueprint: StoryBlueprintIRV1,
        scene_id: str,
        *,
        context: StoryPlanningContext | None = None,
        prior_handoff: str | None = None,
        human_feedback: str | None = None,
        session_id: str | None = None,
        max_output_tokens: int = 6144,
    ) -> tuple[StorySceneScriptIRV1, ModelInvocationAudit | None]:
        resolved_context = context or self.assemble_context(brief)
        scene_match = [
            (index, scene)
            for index, scene in enumerate(blueprint.scenes)
            if scene.scene_id == scene_id
        ]
        if not scene_match:
            raise StoryGenerationError(
                "UNKNOWN_BLUEPRINT_SCENE",
                f"Scene '{scene_id}' not found in blueprint '{blueprint.title}'",
            )
        scene_index, target_scene = scene_match[0]
        prompt = build_scene_script_prompt(
            brief=brief,
            context=resolved_context,
            blueprint=blueprint,
            scene=target_scene,
            scene_index=scene_index,
            session_id=session_id or f"story_v1_{uuid4().hex[:10]}",
            prior_handoff=prior_handoff,
            human_feedback=human_feedback,
            max_output_tokens=max_output_tokens,
        )
        turn = self.model.generate(prompt)
        raw = _extract_structured_payload(turn, STORY_SCENE_SCRIPT_V1)
        try:
            script = StorySceneScriptIRV1.model_validate(raw)
        except ValidationError as error:
            raise StoryGenerationError(
                "SCENE_SCRIPT_SCHEMA_INVALID",
                f"Stage 3 scene '{scene_id}' output failed validation: {error.errors()[0]['msg']}",
                details={"scene_id": scene_id, "errors": error.errors()},
            ) from error

        if script.scene_id != target_scene.scene_id:
            raise StoryGenerationError(
                "SCENE_SCRIPT_ID_MISMATCH",
                f"Scene script returned scene_id '{script.scene_id}', expected '{target_scene.scene_id}'",
            )
        if not any(block.kind in _PLAYABLE_BLOCK_KINDS for block in script.blocks):
            raise StoryGenerationError(
                "SCENE_LACKS_PLAYER_INTERACTION",
                f"Scene '{scene_id}' has no playable interaction block "
                "(player_choice / gameplay_action / combat_or_bias_trigger)",
                details={"scene_id": scene_id},
            )
        return script, turn.invocation

    def run_full_pipeline(
        self,
        brief: StoryBriefContract,
        *,
        selected_concept_id: str | None = None,
        concept_selector: Callable[[StoryConceptSearchIRV1], str] | None = None,
        blueprint_feedback: str | None = None,
        scene_feedback: Mapping[str, str] | None = None,
        session_id: str | None = None,
    ) -> StoryDraftPackageV1:
        """Execute Stage 1 -> Stage 2 -> Stage 3 (scene-by-scene) and assemble one package."""

        run_session = session_id or f"story_v1_{uuid4().hex[:10]}"
        context = self.assemble_context(brief)
        audits: list[dict[str, Any]] = []

        concepts, concept_audit = self.run_concept_search(
            brief, context=context, session_id=run_session
        )
        audits.append(_audit_summary("stage_1_concept_search", concept_audit))

        chosen_id = (
            selected_concept_id
            or (concept_selector(concepts) if concept_selector is not None else concepts.concepts[0].concept_id)
        )
        selected = next((c for c in concepts.concepts if c.concept_id == chosen_id), None)
        if selected is None:
            available = [c.concept_id for c in concepts.concepts]
            raise StoryGenerationError(
                "UNKNOWN_CONCEPT_SELECTION",
                f"Selected concept '{chosen_id}' not in available concepts {available}",
                details={"available_concept_ids": available},
            )

        blueprint, blueprint_audit = self.run_blueprint(
            brief,
            selected,
            context=context,
            human_feedback=blueprint_feedback,
            session_id=run_session,
        )
        audits.append(_audit_summary("stage_2_blueprint", blueprint_audit))

        scene_scripts: list[StorySceneScriptIRV1] = []
        prior_handoff: str | None = None
        for scene in blueprint.scenes:
            script, scene_audit = self.run_scene_script(
                brief,
                blueprint,
                scene.scene_id,
                context=context,
                prior_handoff=prior_handoff,
                human_feedback=(scene_feedback or {}).get(scene.scene_id),
                session_id=run_session,
            )
            scene_scripts.append(script)
            prior_handoff = script.continuity_handoff
            audits.append(_audit_summary(f"stage_3_{scene.scene_id}", scene_audit))

        return StoryDraftPackageV1(
            brief=brief,
            context_fingerprint=context.context_fingerprint,
            reference_ids=list(context.reference_ids),
            concept_search=concepts,
            selected_concept_id=selected.concept_id,
            blueprint=blueprint,
            scene_scripts=scene_scripts,
            stage_audit_summaries=audits,
        )


class DeterministicStoryGenerationModel:
    """Zero-cost offline fixture model implementing ``AgentModel`` for contract & workflow tests."""

    def generate(self, prompt: AgentPrompt) -> ModelTurn:
        payload = prompt.authoring_payload or {}
        if prompt.response_format == STORY_CONCEPT_SEARCH_V1:
            data = self._build_concepts(payload)
        elif prompt.response_format == STORY_BLUEPRINT_V1:
            data = self._build_blueprint(payload)
        elif prompt.response_format == STORY_SCENE_SCRIPT_V1:
            data = self._build_scene(payload)
        else:
            raise StoryGenerationError(
                "UNSUPPORTED_OFFLINE_FORMAT",
                f"DeterministicStoryGenerationModel does not support {prompt.response_format!r}",
            )
        return ModelTurn(
            text=json.dumps(data, ensure_ascii=False),
            structured_output=data,
            finish_reason="stop",
        )

    @staticmethod
    def _cast_names(payload: Mapping[str, Any]) -> tuple[list[dict[str, Any]], str, str]:
        canon_ctx = payload.get("canon_context") or {}
        profiles = list(canon_ctx.get("cast_profiles") or [])
        lead = profiles[0]["display_name"] if profiles else "同伴甲"
        second = profiles[1]["display_name"] if len(profiles) > 1 else lead
        return profiles, lead, second

    def _build_concepts(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        brief = payload.get("brief") or {}
        _, lead, second = self._cast_names(payload)
        setting = brief.get("district_or_setting", "南栈街区")
        title_hint = brief.get("title_hint") or "错拍收据"

        concepts = [
            StoryConceptCandidateV1(
                concept_id="dir_1",
                working_title=f"{title_hint}·反拍账本",
                hook=f"在{setting}深夜清场前十分钟，现场所有电子价牌同时跳出上一位顾客未付的欠单，{lead}的名字被刷上了头号欠款人。",
                central_conflict=f"{lead}拒绝按场地方的要求直接强拆设备，要求先查出是谁改写了账目顺序；{second}则盯紧现场失控的计时装置。",
                anomaly_rule="【回单钟摆】依附于收银热敏机与镜面灯箱的复合异偏：凡被公开报出差额的物件会在三拍内复现上一次交接动作；切断电源只会让旧单据提前吐出，必须打乱同一轮报数次序才能断环。",
                bias_gameplay_hook=f"玩家负责现场比对真假凭证并用「无名之鞘」截断误触发的实体票带，再切入{lead}的偏置在关键瞬间锁住真实参照，逼出隐藏源头。",
                player_core_verb="在限时倒数中比对两份矛盾记录，挑出被篡改的一行并亲自下刀切断伪载体",
                character_friction=f"{lead}要保全现场信誉不肯背锅，{second}嫌麻烦想立刻清场收工，两人对先保人还是先保账当场呛声。",
                ending_payoff="异象反馈环被强行打断，真正动过手脚的匿名委托方露出一角线索但仍未落网，留下后续可追查的实据。",
                differentiation_axis="快节奏证物核对 + 限时断环动作戏",
            ),
            StoryConceptCandidateV1(
                concept_id="dir_2",
                working_title=f"{title_hint}·替位演出",
                hook=f"{setting}一处封存的排练厅半夜自己拉响开场铃，玩家与{lead}一推门就被标成迟到替补，门锁反扣。",
                central_conflict="异象把在场所有人按旧场记表强行排进走位，任何偏离路线的人都会被布景机械逼回起点，必须有人故意演砸一拍才能露出逃生口。",
                anomaly_rule="【空席场记】依附于旧舞台地标与追光灯轨的场域异偏：灯光照到谁，谁就必须重复上一任站在该点位的动作；只有让追光同时照到两个互相冲突的动作信号，反馈才会过载停机。",
                bias_gameplay_hook=f"由玩家诱导追光轨迹并承接重击，再由{lead}在规则边界内制造错位参照，让异象自相矛盾。",
                player_core_verb="走位诱敌并精准卡点打断追光循环",
                character_friction=f"{lead}坚持按自己最顺手的方式硬闯，玩家必须决定顺着对方节奏赌一把，还是当场抢走主导权。",
                ending_payoff="追光轨过载熄灭，众人脱困，但旧场记本最后一页撕掉的签名依然缺失。",
                differentiation_axis="密闭空间机关解谜 + 走位卡点 boss 遭遇",
            ),
            StoryConceptCandidateV1(
                concept_id="dir_3",
                working_title=f"{title_hint}·三分钟加价",
                hook=f"{setting}一场私人竞拍刚落槌，场内所有号码牌突然倒转竞价，谁喊出真话谁就被场域标成拍品。",
                central_conflict=f"主办方想把事故捂成设备故障，{lead}当众拆台反而把自己推上了倒计时拍台，玩家必须在三轮落槌前拆掉幕后诱因。",
                anomaly_rule="【反向槌音】依附于拍卖槌与记价屏的响应型异偏：每落一槌都会按在场者最想隐瞒的顾虑加码锁死出口；只有让出价记录出现零元成交的死循环才能让机制停摆。",
                bias_gameplay_hook=f"玩家在倒计时里向证人套话并用「无名之鞘」斩落干扰屏幕，配合{lead}的偏置在关键三秒翻转全场注意力焦点。",
                player_core_verb="限时盘问拆穿虚报条款，再联手卡点触发零元断环",
                character_friction=f"{lead}故意抬高筹码试探玩家底线，双方在合作与互防之间来回拉扯。",
                ending_payoff="竞拍系统彻底停机，主办方被迫签下现场事故确认单，但真正买走第一件拍品的买家早已提前离场。",
                differentiation_axis="高张力高压对峙 + 心理博弈与卡点翻盘",
            ),
        ]
        return StoryConceptSearchIRV1(concepts=concepts).model_dump(mode="json")

    def _build_blueprint(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        brief = payload.get("brief") or {}
        selected = payload.get("selected_concept") or {}
        profiles, lead, second = self._cast_names(payload)
        scene_count = int(brief.get("target_scene_count", 4))
        setting = brief.get("district_or_setting", "南栈街区")

        cast_roles: list[BlueprintCastEntry] = []
        if brief.get("include_player_protagonist", True):
            cast_roles.append(
                BlueprintCastEntry(
                    character_id="player_defined_protagonist",
                    display_name="玩家",
                    is_temporary_npc=False,
                    scene_motivation="接单到场核实异常、保住现场人员并找出可验证的源头。",
                    voice_anchor="短句切入要害，先看实物再下结论，关键时刻敢接险招。",
                    bias_usage_plan="不使用具名超自然定式，凭现场判断与「无名之鞘」斩断实体干扰。",
                )
            )
        for profile in profiles:
            ability = profile.get("ability") or {}
            cast_roles.append(
                BlueprintCastEntry(
                    character_id=profile["id"],
                    display_name=profile["display_name"],
                    is_temporary_npc=False,
                    scene_motivation=f"处理与自身处境直接相关的现场麻烦，不愿被场地方牵着鼻子走。",
                    voice_anchor="带个人脾气与利落节奏，直接反问、不讲空话。",
                    bias_usage_plan=(
                        f"严格在既有规则边界内发动一次关键介入：{str(ability.get('limitation') or '遵守既有偏置限制')[:120]}"
                    ),
                )
            )
        cast_roles.append(
            BlueprintCastEntry(
                character_id="temp_npc_manager",
                display_name="值班场控",
                is_temporary_npc=True,
                scene_motivation="想赶紧压下事故保住当晚营业，隐瞒了私改线路的失误。",
                voice_anchor="语速快、爱推责、一被抓到细节就露怯。",
                bias_usage_plan="无个人偏置。",
            )
        )

        present = [entry.display_name for entry in cast_roles[:4]]
        scene_templates = [
            ("scene_01", "错拍开场", "确认异常源头并稳住现场", "进入现场直接撞上异常失控，场控隐瞒实情。", "异常二次触发封住主通道，逼出第一轮交锋。", "玩家在现场核对异常日志并做出回应抉择，随后用「无名之鞘」截断逼近的异常载体。", "若误信场控强行断电，载体反扑，从核对节点重试。", "主通道暂时稳住，众人发现异常按特定循环响应。"),
            ("scene_02", "裂口对质", "查明异常维持条件与人为隐瞒", "众人退入侧廊，场控仍想息事宁人。", f"{lead}当场拆穿场控漏报的旧改动，与同伴在推进方式上起争执。", "玩家在两项矛盾证词间亲自指认破绽，锁定真正的现实锚点。", "若指认错锚点，异常会立刻复制旧记录干扰视野，提示重新核对。", "确认异象载体与断环条件，决定由谁承担诱饵位。"),
            ("scene_03", "偏置断环", "配合同伴偏置打破异常闭环", "核心场域进入高压倒计时，退路被异常封死。", "单纯破坏实体只会让载体再生，必须卡在反馈空隙同时改写触发条件。", f"限时切入{lead}偏置介入点，由玩家先破防再把握三秒窗口斩断反馈闭环。", "若错失窗口，反馈重启，回到偏置发动前重试。", "反馈闭环被彻底切断，异象载体失稳崩解。"),
            ("scene_04", "落单收尾", "完成现场交接并保留关键实据", "应急灯光亮起，异常停止活动，现场一片狼藉。", "场控试图含糊过关，真正下手的匿名委托人却留下一枚无法立刻核实的疑点。", "玩家决定如何签署现场记录并回应同伴的最后一句试探。", None, "任务完成，异常停摆，但幕后线索仍悬而未决。"),
            ("scene_05", "余波追线", "核实遗留物件与后续去向", "清理现场时发现一块不属于本场馆的旧编号铭牌。", "铭牌指向另一处街区线索，众人对是否继续深挖意见分歧。", "玩家选择立刻封存递交或暂由事务所跟进。", None, "线索归档，任务正式收束。"),
            ("scene_06", "闭环复核", "确认街区恢复正常秩序", "次日清晨街口重新开门，但残痕仍清晰可见。", "围观者把事故传成怪谈，同伴各自离开回到原本轨迹。", "玩家完成最后一次街面确认与短对话选择。", None, "全篇收束。"),
        ]

        scenes = [
            BlueprintSceneBeat(
                scene_id=sid,
                title=title,
                objective=obj,
                location=f"{setting}·临时封锁现场",
                present_characters=present,
                entering_state=enter,
                conflict_turn=turn,
                player_interaction=interaction,
                failure_or_retry_beat=retry,
                exiting_state=exit_state,
            )
            for sid, title, obj, enter, turn, interaction, retry, exit_state in scene_templates[:scene_count]
        ]

        anomaly = (
            BlueprintAnomalyMechanic(
                working_name="回单钟摆（临时称呼）",
                anchor_carrier="被私自并联的旧热敏终端与镜面灯箱回路",
                trigger_loop=str(selected.get("anomaly_rule") or "公开报出差额即在三拍内复现上一次实体交接动作。"),
                misleading_appearance="表面像设备故障或幽灵催单，诱导人强行拉闸断电。",
                counterplay_and_break_condition="先稳住人员，再用同伴偏置锁住真实参照，玩家在反馈空隙斩断并联锚点实现断环。",
                resolution_state="loop_broken",
            )
            if brief.get("require_anomaly", True)
            else None
        )

        knowledge_matrix = [
            KnowledgeMatrixEntry(
                holder_name="玩家",
                knows_at_start=["接到现场异常委托", "知道不能直接拉闸以免二次伤人"],
                hidden_or_misbelieves=["最初以为只是单一载体失控"],
                learns_in_scene_id=scenes[1].scene_id,
                must_not_know=["幕后匿名下单人的真实姓名"],
            ),
            KnowledgeMatrixEntry(
                holder_name=lead,
                knows_at_start=["熟悉这类场所的台面潜规则", "清楚自己偏置的硬限制"],
                hidden_or_misbelieves=["不确定场控究竟瞒了哪一环"],
                learns_in_scene_id=scenes[1].scene_id,
                must_not_know=["主角过去在第零号出口的未公开细节"],
            ),
            KnowledgeMatrixEntry(
                holder_name="值班场控",
                knows_at_start=["私自并联过旧设备线路"],
                hidden_or_misbelieves=["以为只要断电就能蒙混过关"],
                learns_in_scene_id=scenes[-1].scene_id,
                must_not_know=["异象底层生态机理"],
            ),
        ]

        blueprint = StoryBlueprintIRV1(
            source_concept_id=str(selected.get("concept_id") or "dir_1"),
            title=str(selected.get("working_title") or brief.get("title_hint") or "错拍收据"),
            logline=str(selected.get("central_conflict") or "玩家与同伴在限定时间内拆穿现场隐瞒并切断异常反馈环。"),
            setting_and_time=f"{setting}，深夜清场前，连续约 {brief.get('target_playtime_minutes', 8)} 分钟。",
            cast_roles=cast_roles,
            anomaly_mechanic=anomaly,
            knowledge_matrix=knowledge_matrix,
            scenes=scenes,
            temporary_inventions=["值班场控", "临时封锁现场", "回单钟摆（临时称呼）"],
        )
        return blueprint.model_dump(mode="json")

    def _build_scene(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        target = payload.get("target_scene_blueprint") or {}
        _, lead, _ = self._cast_names(payload)
        scene_id = str(target.get("scene_id") or "scene_01")
        title = str(target.get("title") or "现场切入")
        objective = str(target.get("objective") or "控制局面")
        interaction = str(target.get("player_interaction") or "检查异常载体并果断出手")
        retry_beat = target.get("failure_or_retry_beat")

        blocks = [
            ScriptBlockV1(
                kind="stage_direction",
                text=f"镜头切入{target.get('location', '现场')}。应急灯忽明忽暗，异常声响正卡着节拍逼近。",
            ),
            ScriptBlockV1(
                kind="system_objective",
                text=objective,
            ),
            ScriptBlockV1(
                kind="dialogue",
                speaker=lead,
                delivery="压低声音",
                text="别听场控胡扯，闸拉下去只会让那东西提前翻脸。你看清亮着的那个接头没有？",
            ),
            ScriptBlockV1(
                kind="dialogue",
                speaker="值班场控",
                delivery="发慌",
                text="我真就接回了一根备用线！谁知道它半夜自己开始吐旧单子啊——",
            ),
            ScriptBlockV1(
                kind="player_choice",
                text="面对互相甩锅的现场，决定立刻怎么接手：",
                choices=[
                    PlayerChoiceOptionV1(
                        label="先扣下记录再动手",
                        player_line="把你刚才藏起来的接线表交出来，不然我先不管这台机器。",
                        immediate_reaction=f"值班场控一噎，只能把揉皱的单子递出来；{lead}嗤笑一声：「还算带脑子出门。」",
                        consequence_note="拿到完整锚点顺序，后续断环窗口更宽。",
                    ),
                    PlayerChoiceOptionV1(
                        label="直接拔刃压场",
                        player_line=f"退后两步。{lead}，你盯参照点，正面我来切。",
                        immediate_reaction=f"{lead}立刻顺势占住高点视线：「行，刀别挥歪了。」",
                        consequence_note="直接进入高速交锋，节奏更紧。",
                    ),
                ],
            ),
            ScriptBlockV1(
                kind="combat_or_bias_trigger",
                text=interaction,
                retry_hint=str(retry_beat) if retry_beat else "若操作失误，从异常下一拍起手前立刻重试。",
            ),
            ScriptBlockV1(
                kind="dialogue",
                speaker=lead,
                delivery="收势",
                text="这下安静了。别急着收刀——你看看掉在地上的那半张回执，上面根本不是场馆的章。",
            ),
        ]
        script = StorySceneScriptIRV1(
            scene_id=scene_id,
            title=title,
            objective=objective,
            blocks=blocks,
            continuity_handoff=str(target.get("exiting_state") or "当前障碍已突破，众人转向下一个关键点。"),
        )
        return script.model_dump(mode="json")
