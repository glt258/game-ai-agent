"""Bounded multi-concept search and selection for the V2 production workflow."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, replace
from typing import Any

from agents import (
    AgentModel,
    AgentPrompt,
    ConversationMessage,
    ModelInvocationAudit,
    ModelMalformedResponseError,
    ModelTurn,
    NpcCharacterView,
    NpcRuntimeView,
)
from agents.character_generation_policy import (
    normalize_character_generation_mode,
)
from agents.reliability import generation_phase

from ..context.schema import CharacterPlanningContextV2
from ..taste_guard import (
    BIAS_REPETITION_RULE,
    ORIGIN_CONVERGENCE_RULE,
    build_anti_slop_concept_search_guidance,
    build_anti_slop_concept_selection_guidance,
    evaluate_concept_seed_set_taste,
    requires_grassroots_origin,
)
from .character_concept_v2 import (
    CharacterConceptSeedStatus,
    CharacterConceptSeedV2,
    CharacterConceptSelectionV2,
    CharacterConceptV2Error,
    compute_distinct_concept_axes,
    extract_concept_search_resolved_intent,
    inspect_concept_search_response_shape,
    validate_character_concept_search_response,
    validate_character_concept_selection,
    validate_concept_seed_set,
)
from .character_planner_v2 import (
    CharacterPlannerV1Result,
    build_character_generation_prompt_context,
    render_character_generation_shared_system_prefix,
    run_character_planner_v1,
)

CONCEPT_SEARCH_RESPONSE_FORMAT = "character_concept_search"
CONCEPT_SEARCH_INVOCATION_PURPOSE = "character_concept_search_v2"
CONCEPT_SELECTION_RESPONSE_FORMAT = "character_concept_selection"
CONCEPT_SELECTION_INVOCATION_PURPOSE = "character_concept_selection_v2"

CONCEPT_SEARCH_SYSTEM_CONTRACT = """You are Concept Search v1 in the Character Generation V2 production pipeline.

SYSTEM ROLE
Generate exactly three thin CharacterConceptSeedV2 directions before full planning.

SEARCH RULES
- Concept Search creates anonymous concept directions, not formal names. In one_line_identity use a role or anonymous designation, never a formal character name or Chinese-name / romanization template, even when the user requests names in the final output. Naming belongs to Planner's character_naming stage.
- Diegetic prose must not contain out-of-universe game metadata (A/S grades, rarity, stars, banners, pulling, main/sub DPS, front/backline slots, multipliers, constellations, relics, T0) OR internal entity IDs such as `faction_008` / `division_022`, and NEVER copy request metadata labels (e.g. “成年，A 级前台主攻”) into `one_line_identity`. Always use exact official Chinese organization/unit and district names from `authoritative_canon.items` — NEVER invent nonexistent parent agency names (e.g. never fabricate a “治安裁决体系”) or misspell place names.
- Do not take the first viable concept and produce stylistic or adjective variations; avoid workplace-drama flattening, internet buzzwords, and slogan catchphrases without concrete scenes.
- 先做卡池立绘的第一眼设计：她如何登场，什么轮廓和超现实媒介让人立刻认出她，又有什么私人审美、危险魅力或戏剧反差让人想靠近？用 player_hook 演出选择，用 relationship_axis 给出对手戏，再安放岗位。
- 阵营生态位隔离：先问谁授权、对谁负责、交付什么。跨界人脉仅是经历，主业与收入须符合目标组织职责，不得挪用其他阵营的主营业务。例如应急收容人员不靠拉演艺赞助、调停停演纠纷立身。高规格审美从职责生长，可探索不对称定制战术礼装、收容长风衣或高危调查特遣剪裁，具体服装不设限。
- dramatic_axis 聚焦人物当下的核心执念、私人选择或正在面对的张力；无需交代入队前靠什么行当谋生，过往经历可简略或适当留白，只在服务于当前选择时点出。用 relationship_axis 让对方有自己的立场与利益，不必编造旧街坊欠账或养家负担。可以共享成长背景，但用 differentiation_basis 区分社会资源与处境，避免三套都落入小业转特招或旧行当修补模板。尊重 USER_HARD_REQUIREMENT 和目标阵营 generation_note 明确锁定出身的要求。街区草根只是选项，绝非默认或兜底。
- Inspect project_roster_evidence and authoritative_canon (internal_systems, direct_units, business_units, generation_note, avoid_default_roles). Respect the target organization's social level and duties; 标杆只示范完成度，不复刻配色、场景和媒介组合。
- Semantic Intent Extraction (`resolved_intent`): emit optional `resolved_intent` by matching the brief and hard_constraints against `authoritative_canon.items` (never invent IDs; null when none/excluded): requested `faction_*`, `requested_sub_unit`, `playable` (`true`/`false`/`null`), `rarity` (`"A"`/`"S"`/`null`), `legal_age_status` (`"adult"`/`"minor"`/`"unknown"`; only if stated), `gender_requirement` (`{"required_value":"female"|"male"|null,"forbidden_values":[...],"remain_unspecified":false}` or null), `combat_role_profile` (`{"primary_role":"<canonical_role>"|null,"secondary_roles":[...]}` or null), `forbidden_patterns`.
- Organization Anchoring & Job-Stripped Personality First: ground authority and unit in actual Canon duties. Apply the **JOB-STRIPPED PERSONALITY TEST (脱制服性格测试)**: after removing role, mission and ability, the character still has an individual motive, preference, relationship or voice; work procedure alone is not personality. Calmness, restraint and professional discipline remain valid when supported by individual traits and the organization's ecology.
- 严禁用工作习惯或任务动作冒充性格：性格须在脱离职责、技能与作业习惯后依然成立；不要把 `one_line_identity` 写成岗位说明书，也不要把常规工程作业场景或检测仪器直接充当主要记忆点或异象兵器。
- 三套候选应在性格、说话方式、个人动机与社交习惯上有所区分，不要求固定人格分布或回避冷静、克制、敬业气质；避免三套只用同一种严肃腔调。同时严禁收敛成“全员强袭处置队＋队列嗓门最大＋抢先突进＋拿纸笔抠复盘或与文员／监管员在备注栏吵批注”的单位考核内卷套壳：当目标阵营含多个分队或直属单位时，三套方向应尽量分散到不同行动分队或协作生态位；每位候选都须拥有独立于单位文书之外的都市社会切面、美学领域或带刺的成人趣味（如律政契约、金融博弈、舞台声景、品鉴收藏等），让组织只是她展现个人魅力的舞台。
- Honor faction priority: unless USER_HARD_REQUIREMENT or the brief locks a faction, prioritize HIGH-importance organizations and their 推荐卖点; avoid stereotypes in 避坑; use LOW-importance hubs only as fallback.
- Unconstrained Playable Baseline: unless USER_HARD_REQUIREMENT explicitly requests npc_only, make a distinctive playable concept grounded in supplied Canon and reference evidence; never assume a default job tier, lifestyle or personality.
- Enforce four-axis orthogonal synthesis via Scene-First Causal Unity: (1) an **actable moment and spoken posture** in `player_hook` from institutional daily-life contrast, professional judgment, internal politics, private preference, social friction or urban scene, keeping upbringing and backstory brief or intentionally open unless requested, (2) fact-compatible facets with distinct motives, (3) a recognizable modern silhouette and conceptual medium (redesigned uniform, formalwear, coat, streetwear) shaped by the organization's social level and duties, (4) authentic relationships or friction.
- 禁止 AI 八股句式：player_hook 用带本人脾气的活人对话与动作切入，禁止推销员腔；character_contradiction 与 one_line_identity 禁止“行为 A，却＋反差 B”或“on the surface A, actually B”二段模板。不同侧面须事实自洽并允许独立来历，不复述同一标签。
- Reject generic workwear, disguised civilian-trade aprons/badges, and literal survey or inspection instruments as the entire design. 舞台技师或维修工、修表或后厨学徒、在作训服保留旧队服或号码布的退役运动员、拿小旗或贴纸宣讲的辅导员或文员，都不能靠特招或顾问头衔过关。保留合理经历即可，不必重笔铺陈入队前生计，重点重设计登场、剪裁和异象媒介。
- 返回前遮住职业、异象名与颜色，逐对试演 gameplay_fantasy：玩家何时做决定，错过会失去什么？若仍同一操作链，保留最有戏的一条并从其他人的取舍重推操作；共享介质或冷静气质均可。
- Keep each field grounded in concrete scenes rather than abstract adjective stacking; do not duplicate facts across fields.
- Keep all three concepts inside USER HARD REQUIREMENTS, PROJECT CANON, deterministic semantics, roster evidence, and known GAP limits. Missing context is uncertainty, never permission to invent facts; reference precedent is contrast only, never project truth or a parts catalog; gameplay is one concise fantasy, not a kit or skill loop.
- 每颗种子的 bias_rule 先立住一条“带着独特概念逻辑、契约/因果趣味或仪式感”的个人法则，再写出旁观者肉眼可见、打破日常物理常识的异象结果、触发条件、代价与上限——让角色的审美或处世逻辑长成现实律（如「交手即立约、三印判违约」「视线压沉物体、闭眼瞬间塌落」「承诺未兑现前影子拒不离地」），而不是“击中留下发亮刻痕/回声/票据，再打一下引爆”的换皮延时爆破。仅自己感知反馈、读出意图、多一次反应窗口或预判半拍都不够。gameplay_fantasy 必须用同一异象形成前台打击与战场变化，不靠成稿加兵器特效补救。
- Differentiate the three `bias_rule` values by conceptual law and underlying mechanism (spanning at least two genuinely distinct archetypes across contract/verdict, gravity/spatial warp, timing/shadow exchange, field/entity control, or acoustic/gaze linkage — NEVER three skins of "hit to leave a glowing mark, then detonate"), not by wording: renaming one rule three times is the same failure as adjective variants.
- 创作示意（非 Canon）：影子错位成独立轨迹，声音凝成悬空可击碎的节点，视线落点留下燃烧刻线。另创自己的异象与反制，守住条件、代价、上限。
- 感知、视线、影子、声律、承诺、位置、时间差都可触发，认知触发也须外显。别把三个方向都收成亲手敲打、扣合或修理。concept_id 用简短英文小写蛇形标识（如 echo_fault），概括异象或动作，不用服饰、性暗示与评头论足式外号。
- 对 main_dps，除非用户或 Canon 锁定场地，先在普通空场演示她如何通过战斗动作（命中、冲刺、瞄准、节奏判定等）主动发动、可重复循环地施压并兑现输出；避免把触发写成非战斗跑腿前摇（如先徒步走完路线）或“同一地点一天/当日只能一次”的死锁，特殊地形只能增色，不能靠队友铺场或临时发明装备补洞。
- Relationships are one conceptual axis, not detailed edges. Visuals are one high-level anchor, not an image prompt or clothing inventory.

OUTPUT CONTRACT
Return exactly one valid JSON object matching `response_schema`, with NO markdown fences and NO prose outside JSON.
Top-level JSON shape (root keys MUST ONLY be `concepts` and optional `resolved_intent`):
{"concepts":[{<all 11 seed_fields>}],"resolved_intent":{...}}
- `concepts` (required): JSON array of EXACTLY 3 complete seed objects. Never wrap `concepts` inside `data`, `result`, `response`, `seeds`, or `candidates`, and never return a top-level array.
- `resolved_intent` (optional): object or null (omit if unused). Never emit `notes`, `summary`, `status`, `concept_candidates`, or any other root key.
- Each item in `concepts` must contain ONLY the 11 keys listed in `seed_fields` (`differentiation_basis` is a non-empty array of strings; the other 10 fields are non-empty strings).
- Express each fact once without cross-field restatement, creative-process notes, biography, plan, product metadata, Canon facts, relationship writes, or numeric scores.
"""

CONCEPT_SELECTION_SYSTEM_CONTRACT = """You are Concept Selector v1 in the Character Generation V2 production pipeline.

SYSTEM ROLE
Select exactly one existing concept seed for bounded full Planner elaboration.

SELECTION RULES
- 先满足硬要求。比较各方向主动想要的、私人后果和别人的独特反应；在 selection_reasons 用候选场景说明谁最值得继续了解。CLEAR 只说明未命中探针，不代表魅力。当多个候选同落“击中留光斑/刻痕→再引爆”（SLOP.SET_ACTION_LOOP_OVERLAP）或都困在“强袭队嗓门大＋复盘单批注吵架”的单位内卷套壳时，优先选择具备独特概念法则与仪式感、拥有独立都市社会风味和大人感反差的方向，并在 tradeoffs 说明另外方向被同质化淘汰的原因。
- 核对 selection_requirements、bias_rule 和 major_risk。main_dps 看 `bias_rule`、概念兵器与战斗想象协同后能否在普通空场自主持续输出；严禁只凭偏置不直接加伤或涉及位移、节奏、认知交互就否决非体力型候选。依赖场地、职业加成或只为队友铺场应降序。风险写进 tradeoffs，勿列 preserve_elements，保留用户与 Canon 要求。
- 评级与槽位只属结构化元数据，正文保持世界内叙事；依据 Canon、用户需求、玩法与性格适配、视觉辨识度和叙事潜力比较。
- 对照四项 counterfactual_probes 与 seed_taste_diagnostics，在 tradeoffs 核实操作链与社会处境是否雷同。比较去掉单位后谁仍有前史、选择和关系代价。保留最有张力的方向，指出胜者要补的缺口；提示仅供核实，不按条数扣分。
- 阵营生态位隔离：核对 faction_mandate，淘汰主业越界方向。复刻标杆配色场景、只有心理或数值收益而无外显奇观的降序。selection_reasons 指明旁观者看见什么、如何参与打击；不得编造 Canon。
- Do not choose by 'most unique'. Prefer credible roles and original silhouettes. Never rewrite seeds; compare against existing_roster_collision_list, including signatures.

OUTPUT CONTRACT
Return exactly one JSON object matching CharacterConceptSelection: selected_concept_id, concise selection_reasons, and only necessary compact tradeoffs, preserve_elements, and rejected_reasons arrays. Valid JSON only, no markdown/prose; do not repeat candidate text, seeds, Canon facts, or product metadata.
"""


@dataclass(frozen=True)
class ConceptSearchDiagnostics:
    logical_invocation_count: int
    concept_count: int
    distinct_axes: tuple[str, ...]
    structured_parse_succeeded: bool
    model_invocation: ModelInvocationAudit | None = None
    taste_guard_summary: Mapping[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "logical_invocation_count": self.logical_invocation_count,
            "concept_count": self.concept_count,
            "distinct_axes": list(self.distinct_axes),
            "structured_parse_succeeded": self.structured_parse_succeeded,
            "model_invocation": (
                self.model_invocation.to_dict()
                if self.model_invocation is not None
                else None
            ),
        }
        if self.taste_guard_summary is not None:
            payload["taste_guard_summary"] = deepcopy(dict(self.taste_guard_summary))
        return payload


@dataclass(frozen=True)
class ConceptSearchResult:
    seeds: tuple[CharacterConceptSeedV2, ...]
    diagnostics: ConceptSearchDiagnostics
    raw_resolved_intent: Mapping[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "seeds": [seed.to_dict() for seed in self.seeds],
            "diagnostics": self.diagnostics.to_dict(),
        }
        if self.raw_resolved_intent is not None:
            payload["raw_resolved_intent"] = dict(self.raw_resolved_intent)
        return payload


@dataclass(frozen=True)
class ConceptSelectionDiagnostics:
    logical_invocation_count: int
    selected_concept_id: str
    structured_parse_succeeded: bool
    model_invocation: ModelInvocationAudit | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "logical_invocation_count": self.logical_invocation_count,
            "selected_concept_id": self.selected_concept_id,
            "structured_parse_succeeded": self.structured_parse_succeeded,
            "model_invocation": (
                self.model_invocation.to_dict()
                if self.model_invocation is not None
                else None
            ),
        }


@dataclass(frozen=True)
class ConceptSelectionResult:
    seeds: tuple[CharacterConceptSeedV2, ...]
    selection: CharacterConceptSelectionV2
    selected_seed: CharacterConceptSeedV2
    diagnostics: ConceptSelectionDiagnostics

    def to_dict(self) -> dict[str, Any]:
        return {
            "seeds": [seed.to_dict() for seed in self.seeds],
            "selection": self.selection.to_dict(),
            "selected_seed": self.selected_seed.to_dict(),
            "diagnostics": self.diagnostics.to_dict(),
        }


@dataclass(frozen=True)
class CharacterPlanningV2Phase4Result:
    search: ConceptSearchResult
    selection: ConceptSelectionResult
    planner: CharacterPlannerV1Result

    @property
    def logical_invocation_count(self) -> int:
        return (
            self.search.diagnostics.logical_invocation_count
            + self.selection.diagnostics.logical_invocation_count
            + self.planner.diagnostics.logical_invocation_count
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "search": self.search.to_dict(),
            "selection": self.selection.to_dict(),
            "planner": self.planner.to_dict(),
            "logical_invocation_count": self.logical_invocation_count,
        }

def build_concept_search_prompt(
    context: CharacterPlanningContextV2,
    *,
    retry_feedback: Mapping[str, Any] | None = None,
    recent_batches: tuple[tuple[str, ...], ...] = (),
    reasoning_mode: str = "balanced",
    output_token_budget: int | None = None,
) -> AgentPrompt:
    if not isinstance(context, CharacterPlanningContextV2):
        raise TypeError("context must be a CharacterPlanningContextV2")
    static_context, dynamic_context = build_character_generation_prompt_context(context)
    planning_context = deepcopy(dynamic_context)
    relationship_context = planning_context.get("relationship_context", {})
    planning_context["relationship_context"] = {
        key: relationship_context[key]
        for key in ("requested", "unresolved")
        if key in relationship_context
    }
    payload: dict[str, Any] = {
        "seed_fields": [
            "concept_id",
            "one_line_identity",
            "dramatic_axis",
            "character_contradiction",
            "player_hook",
            "relationship_axis",
            "gameplay_fantasy",
            "bias_rule",
            "visual_anchor",
            "differentiation_basis",
            "major_risk",
        ],
        "required_concept_count": 3,
        "anti_slop_guidance": build_anti_slop_concept_search_guidance(compact=True),
        "task_summary": (
            "Return one JSON object with top-level key 'concepts' (array of 3 complete "
            "seed objects using seed_fields) and optional 'resolved_intent'; anonymous roles only; "
            "no extra root keys or finalized names."
        ),
        "planning_context": planning_context,
        "target_affiliation_id": context.intent.requested_affiliation_id,
    }
    if recent_batches:
        payload["recent_batches"] = recent_batches
    if retry_feedback is not None:
        payload["resample_feedback"] = dict(retry_feedback)
    return _prompt(
        system_contract=CONCEPT_SEARCH_SYSTEM_CONTRACT,
        character_id="concept-search-v2",
        display_name="Character Concept Search v1",
        response_format=CONCEPT_SEARCH_RESPONSE_FORMAT,
        session_id=f"character-concept-search-v2:{context.plan_v2.request_id}",
        invocation_purpose=CONCEPT_SEARCH_INVOCATION_PURPOSE,
        payload=payload,
        message=(
            "Return one JSON object whose root keys are only 'concepts' "
            "(an array of exactly 3 distinct complete seed objects) and optional 'resolved_intent'."
        ),
        shared_system_prefix=render_character_generation_shared_system_prefix(static_context),
        reasoning_mode=reasoning_mode,
        output_token_budget=output_token_budget,
    )


def _origin_locked(
    context: CharacterPlanningContextV2,
    resolved_intent: Mapping[str, Any] | None = None,
) -> bool:
    """Only positive user constraints and the target's own generation note can lock origin."""
    requirements = [context.intent.raw_request]
    requirements.extend(
        item.value for item in context.plan_v2.constraints
        if item.key == "hard_constraint" and item.kind.value == "HARD"
    )
    if any(requires_grassroots_origin(text) for text in requirements):
        return True

    target = context.intent.requested_affiliation_id or (resolved_intent or {}).get("requested_affiliation_id")
    if not isinstance(target, str) or not target:
        return False
    for item in context.canon:
        if item.entity_type != "faction" or item.entity_id != target:
            continue
        # The summary also contains recommended units and avoid_default_roles.
        # Neither is a requirement about where someone grew up.
        return any(
            requires_grassroots_origin(part.removeprefix("生成原则:"), generation_note=True)
            for part in (item.summary or "").split(" | ") if part.startswith("生成原则:")
        )
    return False


def build_concept_selector_prompt(
    context: CharacterPlanningContextV2,
    seeds: Sequence[CharacterConceptSeedV2],
    *,
    recent_batches: tuple[tuple[str, ...], ...] = (),
    reasoning_mode: str = "balanced",
    output_token_budget: int | None = None,
) -> AgentPrompt:
    if not isinstance(context, CharacterPlanningContextV2):
        raise TypeError("context must be a CharacterPlanningContextV2")
    valid_seeds = validate_concept_seed_set(seeds)
    static_context, dynamic_context = build_character_generation_prompt_context(context)
    requirements = dynamic_context["user_requirements"]
    intent = requirements["intent"]
    # Role and playable metadata live outside the hard-constraint list, even
    # after semantic rebinding. Keep them dynamic and out of the shared prefix.
    target = {
        key: intent[key]
        for key in (
            "playable", "rarity_tier", "legal_age_status", "gender_requirement",
            "requested_affiliation_id", "requested_sub_unit", "forbidden_patterns", "design_goals",
        )
        if key in intent
    }
    profile = dynamic_context.get("requested_role_profile") or intent.get("combat_role_profile")
    if profile:
        target["combat_role_profile"] = profile
    if intent.get("raw_request"):
        target["brief"] = intent["raw_request"][:360]
    # Selector does not receive full Canon. Supply just the requested faction's
    # core function and generation note, without reordering the shared prefix.
    faction_id = target.get("requested_affiliation_id")
    for faction in static_context["authoritative_canon"]["items"]:
        if not faction_id or faction.get("entity_type") != "faction" or faction.get("entity_id") != faction_id:
            continue
        parts = (faction.get("summary") or "").split(" | ")
        note = next((part for part in parts if part.startswith("生成原则:")), "")
        # The final segment is the core function when supplied. Preserve full
        # sentences so a trimmed exception cannot invert an authority boundary.
        target["faction_mandate"] = " | ".join(dict.fromkeys(filter(None, (parts[-1], note))))
        break
    roster_collision_list = []
    for item in static_context["project_roster_evidence"]["characters"]:
        entry = {
            "character_id": item["character_id"],
            "name": item["name"],
            "identity_anchor": item.get("identity_anchor"),
        }
        if item.get("presence") and item.get("signature_medium"):
            entry["signature"] = item["presence"][:44] + " / " + item["signature_medium"][:24]
        roster_collision_list.append(entry)
    payload = {
        "task_summary": (
            "Return CharacterConceptSelection JSON: selected_concept_id and non-empty "
            "selection_reasons. Pick one unchanged seed by role fit, hard constraints, "
            "Canon, diagnostics and the four probes; do not repeat candidate text."
        ),
        "counterfactual_probes": build_anti_slop_concept_selection_guidance(compact=True)[
            "counterfactual_probes"
        ],
        "planning_context_summary": {
            "existing_roster_collision_list": roster_collision_list,
            "hard_requirements": requirements["constraints"]["hard"],
        },
        "selection_requirements": target,
        "seed_taste_diagnostics": {
            concept_id: {
                "status": report.status,
                "triggered_rules": list(report.triggered_rules),
                "findings": [
                    {
                        "rule_id": item.rule_id,
                        "severity": item.severity,
                        "field_path": item.field_path,
                        "message": item.message,
                        "matched_terms": list(item.matched_terms),
                    }
                    for item in report.findings
                ],
            }
            for concept_id, report in evaluate_concept_seed_set_taste(
                valid_seeds, origin_locked=_origin_locked(context), brief=context.intent.raw_request
            ).items()
        },
    }
    if recent_batches:
        payload["recent_batches"] = recent_batches
    payload["candidate_seeds"] = [seed.to_provider_dict() for seed in valid_seeds]
    return _prompt(
        system_contract=CONCEPT_SELECTION_SYSTEM_CONTRACT,
        character_id="concept-selector-v2",
        display_name="Character Concept Selector v1",
        response_format=CONCEPT_SELECTION_RESPONSE_FORMAT,
        session_id=f"character-concept-selector-v2:{context.plan_v2.request_id}",
        invocation_purpose=CONCEPT_SELECTION_INVOCATION_PURPOSE,
        payload=payload,
        message="Select exactly one existing concept seed for Planner elaboration.",
        shared_system_prefix=(
            "Character Generation V2 Selector. Select only from the supplied candidate seeds; "
            "do not invent Canon facts or rewrite a candidate."
        ),
        reasoning_mode=reasoning_mode,
        output_token_budget=output_token_budget,
    )


def run_concept_search_v2(
    context: CharacterPlanningContextV2,
    model: AgentModel,
    *,
    initial_timeout_seconds: float | None = None,
    retry_feedback: Mapping[str, Any] | None = None,
    recent_batches: tuple[tuple[str, ...], ...] = (),
    reasoning_mode: str = "balanced",
    output_token_budget: int | None = None,
) -> ConceptSearchResult:
    prompt = build_concept_search_prompt(
        context,
        retry_feedback=retry_feedback,
        recent_batches=recent_batches,
        reasoning_mode=reasoning_mode,
        output_token_budget=output_token_budget,
    )
    if initial_timeout_seconds is not None:
        prompt = replace(prompt, request_timeout_seconds=initial_timeout_seconds)
    try:
        turn = model.generate(prompt)
    except ModelMalformedResponseError as error:
        error.phase = "concept_search"
        error.response_format = prompt.response_format
        raise
    try:
        structured = _structured_output(turn)
        seeds = validate_character_concept_search_response(structured)
        raw_resolved_intent = extract_concept_search_resolved_intent(structured)
    except CharacterConceptV2Error as error:
        _attach_response_failure_context(
            error,
            prompt=prompt,
            turn=turn,
            failed_phase="concept_search",
        )
        raise
    distinct_axes = compute_distinct_concept_axes(seeds)
    taste_reports = evaluate_concept_seed_set_taste(
        seeds, origin_locked=_origin_locked(context, raw_resolved_intent), brief=context.intent.raw_request
    )
    taste_guard_summary = {
        concept_id: report.to_dict()
        for concept_id, report in taste_reports.items()
    }
    return ConceptSearchResult(
        seeds=seeds,
        diagnostics=ConceptSearchDiagnostics(
            logical_invocation_count=1,
            concept_count=3,
            distinct_axes=distinct_axes,
            structured_parse_succeeded=True,
            model_invocation=turn.invocation,
            taste_guard_summary=taste_guard_summary,
        ),
        raw_resolved_intent=raw_resolved_intent,
    )


def _resample_feedback_from_reports(
    reports: Mapping[str, Any],
    *,
    reason: str,
) -> dict[str, Any]:
    instructions = {
        BIAS_REPETITION_RULE: "偏置重复。区分改变的现象和行动后果，保留不同的方向，不能只换人名或触发词。",
        ORIGIN_CONVERGENCE_RULE: "多个方向向街头、平民小业或旧队服拼贴路径收拢；请拉开成长生态与社会层位，无需强行交代入队前生计，用当下立场与高辨识度都市身份立住人物。",
    }
    return {
        "reason": reason,
        "instruction": instructions.get(
            reason, "All three candidates failed taste checks. Generate three substantively distinct "
            "playable directions avoiding the triggered rules and matched terms below.",
        ),
        "candidates": [
            {
                "concept_id": concept_id,
                "findings": [
                    {
                        "rule_id": item["rule_id"],
                        "message": item["message"],
                        "matched_terms": item["matched_terms"],
                    }
                    for item in report["findings"]
                ],
            }
            for concept_id, report in reports.items()
        ],
    }


def run_concept_search_with_bounded_resample(
    context: CharacterPlanningContextV2,
    model: AgentModel,
    *,
    initial_timeout_seconds: float | None = None,
    recent_batches: tuple[tuple[str, ...], ...] = (),
    reasoning_mode: str = "balanced",
    output_token_budget: int | None = None,
) -> ConceptSearchResult:
    """Share a single retry across all-seed failure and set-level convergence."""

    first = run_concept_search_v2(
        context,
        model,
        initial_timeout_seconds=initial_timeout_seconds,
        recent_batches=recent_batches,
        reasoning_mode=reasoning_mode,
        output_token_budget=output_token_budget,
    )
    # Reuse the contextual verdict, including any origin lock resolved during Search.
    first_reports = first.diagnostics.taste_guard_summary or {}
    first_bad = sum(report["status"] == "RESAMPLE_RECOMMENDED" for report in first_reports.values())
    reason = next(
        (rule for rule in (ORIGIN_CONVERGENCE_RULE, BIAS_REPETITION_RULE)
         if any(rule in report["triggered_rules"] for report in first_reports.values())),
        None,
    )
    if first_bad < len(first.seeds) and not reason:
        return first
    try:
        second = run_concept_search_v2(
            context,
            model,
            recent_batches=recent_batches,
            retry_feedback=_resample_feedback_from_reports(
                first_reports, reason=reason or "ALL_CANDIDATES_RESAMPLE_RECOMMENDED"
            ),
            reasoning_mode=reasoning_mode,
            output_token_budget=output_token_budget,
        )
    except CharacterConceptV2Error as error:
        if isinstance(first.diagnostics.model_invocation, ModelInvocationAudit):
            existing = tuple(getattr(error, "model_invocations", ()))
            if first.diagnostics.model_invocation not in existing:
                error.model_invocations = (first.diagnostics.model_invocation, *existing)
        raise
    second_reports = second.diagnostics.taste_guard_summary or {}
    second_bad = sum(report["status"] == "RESAMPLE_RECOMMENDED" for report in second_reports.values())
    chosen = second if second_bad <= first_bad else first
    total_calls = (
        first.diagnostics.logical_invocation_count
        + second.diagnostics.logical_invocation_count
    )
    return ConceptSearchResult(
        seeds=chosen.seeds,
        diagnostics=ConceptSearchDiagnostics(
            logical_invocation_count=total_calls,
            concept_count=chosen.diagnostics.concept_count,
            distinct_axes=chosen.diagnostics.distinct_axes,
            structured_parse_succeeded=chosen.diagnostics.structured_parse_succeeded,
            model_invocation=chosen.diagnostics.model_invocation,
            taste_guard_summary=chosen.diagnostics.taste_guard_summary,
        ),
        raw_resolved_intent=chosen.raw_resolved_intent or first.raw_resolved_intent,
    )


def run_concept_selector_v2(
    context: CharacterPlanningContextV2,
    seeds: Sequence[CharacterConceptSeedV2],
    model: AgentModel,
    *,
    recent_batches: tuple[tuple[str, ...], ...] = (),
    reasoning_mode: str = "balanced",
    output_token_budget: int | None = None,
) -> ConceptSelectionResult:
    valid_seeds = validate_concept_seed_set(seeds)
    prompt = build_concept_selector_prompt(
        context,
        valid_seeds,
        recent_batches=recent_batches,
        reasoning_mode=reasoning_mode,
        output_token_budget=output_token_budget,
    )
    try:
        turn = model.generate(prompt)
    except ModelMalformedResponseError as error:
        error.phase = "selector"
        error.response_format = prompt.response_format
        raise
    try:
        selection = validate_character_concept_selection(
            _structured_output(turn), valid_seeds
        )
        selected_seed = next(
            seed
            for seed in valid_seeds
            if seed.concept_id == selection.selected_concept_id
        )
        selected = selected_seed.with_status(CharacterConceptSeedStatus.SELECTED)
        if selected.to_provider_dict() != selected_seed.to_provider_dict():
            raise CharacterConceptV2Error("Selector altered the selected seed")
    except CharacterConceptV2Error as error:
        _attach_response_failure_context(
            error,
            prompt=prompt,
            turn=turn,
            failed_phase="selector",
        )
        raise
    return ConceptSelectionResult(
        seeds=valid_seeds,
        selection=selection,
        selected_seed=selected,
        diagnostics=ConceptSelectionDiagnostics(
            logical_invocation_count=1,
            selected_concept_id=selection.selected_concept_id,
            structured_parse_succeeded=True,
            model_invocation=turn.invocation,
        ),
    )


def run_character_planning_v2_phase4(
    context: CharacterPlanningContextV2,
    model: AgentModel,
    *,
    planner_model: AgentModel | None = None,
    reasoning_mode: str = "balanced",
    search_output_token_budget: int | None = None,
    selector_output_token_budget: int | None = None,
    planner_output_token_budget: int | None = None,
) -> CharacterPlanningV2Phase4Result:
    """Run one search, one selection, and one existing Planner invocation."""

    if not isinstance(context, CharacterPlanningContextV2):
        raise TypeError("context must be a CharacterPlanningContextV2")
    with generation_phase("concept_search"):
        search = run_concept_search_with_bounded_resample(
            context,
            model,
            reasoning_mode=reasoning_mode,
            output_token_budget=search_output_token_budget,
        )
    with generation_phase("selector"):
        selection = run_concept_selector_v2(
            context,
            search.seeds,
            model,
            reasoning_mode=reasoning_mode,
            output_token_budget=selector_output_token_budget,
        )
    with generation_phase("planner"):
        planner = run_character_planner_v1(
            context.plan_v2,
            context,
            planner_model or model,
            selected_concept_seed=selection.selected_seed,
            direction_tradeoffs=selection.selection.tradeoffs,
            reasoning_mode=reasoning_mode,
            output_token_budget=planner_output_token_budget,
        )
    return CharacterPlanningV2Phase4Result(search, selection, planner)


def _structured_output(turn: ModelTurn) -> object:
    if not isinstance(turn, ModelTurn):
        raise CharacterConceptV2Error("Concept model must return ModelTurn")
    if turn.structured_output is not None:
        return turn.structured_output
    if not isinstance(turn.text, str) or not turn.text.strip():
        raise CharacterConceptV2Error("Concept model returned no structured output")
    try:
        return json.loads(turn.text)
    except json.JSONDecodeError as error:
        raise CharacterConceptV2Error("Concept model returned malformed JSON") from error


def _attach_response_failure_context(
    error: CharacterConceptV2Error,
    *,
    prompt: AgentPrompt,
    turn: ModelTurn,
    failed_phase: str,
) -> None:
    """Keep the rejected response's contract and invocation audit on the error."""

    error.response_format = prompt.response_format
    error.failed_phase = failed_phase
    if error.field_path:
        field_path = error.field_path.removesuffix("[]")
        if failed_phase == "concept_search" and field_path not in {
            "response",
            "concepts",
            "resolved_intent",
        } and not field_path.startswith("concepts"):
            field_path = f"concepts[*].{field_path}"
        elif failed_phase == "selector" and field_path not in {
            "response",
            "selection",
        } and not field_path.startswith("selection"):
            field_path = f"selection.{field_path}"
        error.field_path = field_path
    elif failed_phase == "concept_search":
        error.field_path = "concepts"
    else:
        error.field_path = "selection"

    invocation = turn.invocation if isinstance(turn, ModelTurn) else None
    response_mode = (
        invocation.response_contract
        if isinstance(invocation, ModelInvocationAudit)
        else None
    )
    if failed_phase == "concept_search":
        diag = (
            dict(error.contract_diagnostics)
            if isinstance(error.contract_diagnostics, Mapping)
            else inspect_concept_search_response_shape(
                turn.structured_output if isinstance(turn, ModelTurn) else None,
                contract_reason="CANDIDATE_VALIDATION_FAILED",
                stage=failed_phase,
                response_mode=response_mode,
            )
        )
        diag["stage"] = failed_phase
        diag["response_mode"] = response_mode
        error.contract_diagnostics = diag
    if isinstance(invocation, ModelInvocationAudit):
        audited = replace(
            invocation,
            logical_stage=invocation.logical_stage or failed_phase,
            contract_diagnostics=(
                error.contract_diagnostics
                if isinstance(error.contract_diagnostics, Mapping)
                else invocation.contract_diagnostics
            ),
        )
        error.model_invocations = (audited,)


def _prompt(
    *,
    system_contract: str,
    character_id: str,
    display_name: str,
    response_format: str,
    session_id: str,
    invocation_purpose: str,
    payload: Mapping[str, Any],
    message: str,
    shared_system_prefix: str | None = None,
    reasoning_mode: str = "balanced",
    output_token_budget: int | None = None,
) -> AgentPrompt:
    normalized_mode = normalize_character_generation_mode(reasoning_mode)
    return AgentPrompt(
        system_contract=system_contract,
        character=NpcCharacterView(
            character_id,
            display_name,
            "planning",
            (),
            (),
            "structured planning",
            "structured planning",
            (),
            "no factual claims",
            "planner",
        ),
        runtime=NpcRuntimeView(
            "planner_v2",
            "Character Generation v2",
            None,
            (),
            (),
        ),
        messages=(ConversationMessage("user", message),),
        available_tools=(),
        session_id=session_id,
        turn_number=1,
        response_format=response_format,
        authoring_payload=payload,
        invocation_purpose=invocation_purpose,
        request_timeout_seconds=180.0,
        shared_system_prefix=shared_system_prefix,
        reasoning_mode=normalized_mode,
        timeout_retry_policy="character_generation_v2",
        max_output_tokens=output_token_budget,
    )


__all__ = [
    "CONCEPT_SEARCH_INVOCATION_PURPOSE",
    "CONCEPT_SEARCH_RESPONSE_FORMAT",
    "CONCEPT_SEARCH_SYSTEM_CONTRACT",
    "CONCEPT_SELECTION_INVOCATION_PURPOSE",
    "CONCEPT_SELECTION_RESPONSE_FORMAT",
    "CONCEPT_SELECTION_SYSTEM_CONTRACT",
    "ConceptSearchDiagnostics",
    "ConceptSearchResult",
    "ConceptSelectionDiagnostics",
    "ConceptSelectionResult",
    "CharacterPlanningV2Phase4Result",
    "build_concept_search_prompt",
    "build_concept_selector_prompt",
    "run_concept_search_v2",
    "run_concept_search_with_bounded_resample",
    "run_concept_selector_v2",
    "run_character_planning_v2_phase4",
]
