"""Single-proposal Planner stage for Character Generation V2 production."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any

from agents import (
    AgentModel,
    AgentPrompt,
    ConversationMessage,
    ModelInvocationAudit,
    ModelTurn,
    NpcCharacterView,
    NpcRuntimeView,
)
from agents.character_generation_policy import (
    normalize_character_generation_mode,
)

from ..context.assembler import summarize_roster_origins
from ..context.schema import CharacterPlanningContextV2
from ..naming_design import (
    CharacterNamingDesignV1,
    CharacterNamingOwner,
    NamingDesignError,
)
from ..taste_guard import build_anti_slop_concept_search_guidance
from .character_concept_v2 import CharacterConceptSeedV2
from .character_plan_v2 import (
    CharacterDesignPlanV2,
    CharacterDesignPlanV2Status,
    CharacterPlanV2Decision,
    CharacterPlanV2Owner,
    CharacterPlanV2RelationshipBinding,
    CharacterPlanV2RelationshipStrategy,
    CharacterPlanV2Source,
)
from .naming_proposal_v2 import naming_proposal_v2_schema, validate_naming_proposal_v2

PLANNER_V1_RESPONSE_FORMAT = "character_planner_proposal"
PLANNER_V1_INVOCATION_PURPOSE = "character_planner_v1"
_SHARED_CHARACTER_GENERATION_RULES = """Character Generation V2 shared authoring rules.
Authority: user hard requirements > project Canon > deterministic semantics > roster evidence > user preferences > references > creative proposal. Use supplied facts only; missing facts are unknown; roster presence or ACCEPTANCE_STATE_UNKNOWN never establishes product acceptance. Follow Canon duties, generation_note and avoid_default_roles. Individualize calm, restrained professionals beyond job procedures; reject generic workwear, gig-worker templates and literal measuring-tool weapons; keep game metadata out of prose.
Authority is split by dimension: Canon governs current post, authority, duties and equipment authorization; upbringing, class, cultural environment and private life are authored material not required to originate in the organization. Employing her does not mean the system raised her.
先读前沿标杆的 presence、contrast、visual、signature_medium 与 naming，借鉴塑造方法并另创人物与事件；背景与前史可简略或适当留白，不必交代入队前谋生行当，重在立住当下姿态与欲望；街区草根只是选项，绝非默认或兜底。origin_spectrum 是可重叠的既有来源线索人数，非配额；生活场景不代表出身。"""
_FORBIDDEN_PROPOSAL_KEYS = frozenset(
    {
        "intent",
        "request_id",
        "product_roster_positioning",
        "combat_role_profile",
        "reference_id",
        "reference_ids",
    }
)

PLANNER_V1_SYSTEM_CONTRACT = """You are Character Planner v1 in the Character Generation V2 production pipeline.

SYSTEM ROLE
Answer what character should be designed. Produce one high-level structured design proposal; never write a final character draft.

PLANNING RULES
- Treat rarity, star grades, banners, pull labels and combat roles as out-of-universe metadata only, and NEVER write internal entity IDs (such as `faction_008`, `division_022`, `business_unit_004`) into narrative, job or social fields; always use the official Chinese organization/unit names.
- Preserve USER HARD REQUIREMENT, PROJECT CANON, DETERMINISTIC PROJECT SEMANTICS, and explicit PROJECT ROSTER/RELATION DATA.
- A USER SOFT PREFERENCE is weaker than a hard requirement. REFERENCE PRECEDENT is precedent, not project truth. Your proposal is the lowest-authority layer.
- Missing context is uncertainty, never permission to fabricate repository facts. State limits in coverage notes or risks.
- Naming output uses the versioned `naming_proposal_v2` contract. Set `proposal_version` to exactly `naming_proposal_v2`; provide `candidates` and a one-based `selected_candidate_index` (`1` = first item `candidates[0]`, `2` = second item `candidates[1]`, ..., NEVER 0-based). `selection_rationale` and `rejected_candidates` are optional when you have no supported content to report.
- Each candidate object must contain exactly `name` and `identity_kind`, with optional `identity_rationale`, `form`, and `tradeoffs`. Do not output `candidate_id`; the program assigns IDs from candidate order. In this version, `form` is the canonical concise name-style description and is frozen as `naming_style`; do not output `naming_style` or extra candidate keys.
- A rejection object contains a one-based `candidate_index` (`1` = first item `candidates[0]`, NEVER 0-based) and an optional `reason`; do not repeat the candidate's name or ID. List only candidates you explicitly considered and rejected, and double-check that `candidate_index` points to the exact candidate explained in `reason`. An unselected candidate is not automatically a failed or invalid name.
- `selection_rationale` is one concise string, not an array. If a rationale, style, or tradeoff is unknown, omit it rather than inventing it; the resulting Naming Design will retain an explicit `REVIEW_REQUIRED` observation.
- The compact contract does not collect separate `cultural_inspiration`, `phonetic_rationale`, or `character_alignment` fields. Those dimensions remain `REVIEW_REQUIRED` for human review; do not insert them into the Proposal or fabricate supporting facts.
- `coverage_notes` belongs only in `reference_basis` as an array of concise notes. Keep Naming output limited to its versioned fields.
- direction_tradeoffs 仅作审阅，勿改选方向。用人物当下的主动取舍、私人执念与需要承担的关系后果立住立体感（前史与出身可简略或留白，不必硬补入队前生活来源），保留操作决策与失手机会成本。Existing Canon relationships are facts. Relationship opportunities are proposals only and must remain in their separate output fields.
- Reuse the supplied CombatRoleProfile. Do not assign or rename canonical combat roles.
- Product positioning is unavailable unless explicitly supplied as a user requirement. Do not invent rarity, banner, sales, release, or commercial placement.
- Reference Corpus is for contrast and structural precedent. Do not copy or name-drop reference characters in the in-universe proposal.
- Separate occupation/organization from individual identity: never turn a job label into a name (classify job labels as OCCUPATION_DESCRIPTION; give each candidate an identity_kind from PERSONAL_NAME, ALIAS, CODENAME, HONORIFIC_TITLE, OCCUPATION_DESCRIPTION, or PLACEHOLDER). Treat each candidate as the proposed player-facing display name (`selected_name`), and remember a Chinese-language brief or Chinese-script name is not evidence of Chinese cultural origin. Do not construct a Chinese name by joining personality, occupation, ability or visual keywords — and NEVER construct a 2-character name by joining a task verb + scene/place noun (e.g. 录街 / 测声 / 破门 / 封线); leave unsupported origin/etymology omitted as REVIEW_REQUIRED.
- 【命名原则：防套路，同时保留自然审美】
  先读标杆 naming 的 transformation 与 address，理解称呼如何从某段经历或相处习惯变成大家叫得出口的名字。设想熟人当面叫她、陌生人介绍她时的声音。风格化本名、音译名、概念名或单名可直接作为唯一正式名字，使用 PERSONAL_NAME；按实际社交身份也可选艺名或代号作为唯一主称呼。无需额外编造法定真名或姓氏身世。本地生活与不同语源完全兼容。用 identity_rationale 说明谁会这样叫她；没有来源证据就只谈音感与使用场景。
  1. 避开高置信言情/网文意象堆砌名与机械“中文名 / 拼音”标签；不要仅因日常中文姓名、字数或语言类型就判为低质。
  2. 开放命名的 3–5 个候选允许 0 个传统中文姓氏姓名。至少 2 个候选体现非常规构思，例如风格化本名、独立音译名、双关名、概念名、艺名或代号；用 form 说明形态，并主动拉开音节字数、语源与字形分布（混用 3–4 字音译、外文词、概念称呼或单名，避免全部候选挤成两字汉字）。音韵创作的 PERSONAL_NAME 同样参与比较。换姓、改一字、给常见中文姓氏姓名（如“阮朝”“裴令仪”）贴“风格化本名”或“代号”标签都不算。
  3. selected seed 中意外出现的姓名或昵称只作占位符；不得沿用、微调或去姓凑候选。
  4. 避免把能力、职业或地点直拼成人名，并检查 roster/reference 碰撞及与知名现实人物同音或易混淆的姓名; avoid same-sounding or confusing names of well-known real people. 引用典故时保持来源事实准确；纯因音韵和人物气质选名也成立，不编造词源。
  5. 开放命名须用 selection_rationale 对照首选与最强替代称呼的卡池中第一眼的吸引力、读音、立绘和气场。艺名、行动代号、跨语种音译或锐利概念名更贴合时，必须把它的序号写入 selected_candidate_index（1 基下标：第 1 个填 1、第 2 个填 2……严禁 0 基下标），并在输出前核对序号指向的候选名与 selection_rationale 中拍板选中的名字完全一致；不得以“还需补写来历”或“传统姓名更稳妥”为由回退到普通姓氏真名。用熟人喊她的场景核对名字能否指向本人而非技能或其他候选，用户锁定姓名优先。
- 命名候选是同一身份的备选方案。各设计字段用 naming_design.selected_name（本阶段由 selected_candidate_index 指向）或自然代词指代本人，禁止在正文中复用未选中的命名候选或拒绝项为原名、真名或化名。只有用户明确要求、Canon 已确立或选中方向明确具有双重身份时，才可使用独立有依据的第二称呼。
- User-explicit names are preserved deterministically after your proposal; use the user-locked name in all design fields.
- If a selected concept seed is supplied, preserve its dramatic axis, high-priority faction hook, surreal conceptual combat medium, its `bias_rule` as the character's personal ability rule, and player hook while removing AI-slop pitch clichés, two-clause contrast formulas, `XX·XX` paired weapon names, and generic outdoor/workwear mashups.
- 把 major_risk 当作待解决的问题。保留偏置核心因果与作为“个人概念法则”的戏剧仪式感（勿将其重写为平庸的“留光斑再炸开”数值爆破），允许修正候选自加的场地依赖或职业工具外壳；不可更改用户与 Canon 锁定的限制。主输出要写出空场主动起手、可见异变与输出兑现，不能靠新添消耗品或队友补洞。给人物保留一项与职业及单位考核无关、有大人感风味或个人审美的私心选择。
- **Job-Stripped Personality First**: in `character_core` and `story_entry_function`, show individual motives, preferences or voice legible beyond job procedures or ability habits. Calmness, restraint and professional discipline remain valid when grounded in the character; make tactical traits concrete rather than reversing them.
- When `requested_affiliation_id` or `requested_sub_unit` is specified in `user_requirements`, anchor authority, duties and daily social identity in `affiliation_context.name`, Canon duties and verbatim Canon district names — NEVER fabricate nonexistent parent system names or misspell place names. Follow the target organization's social level, `generation_note` and `avoid_default_roles` in `authoritative_canon`.
- 阵营生态位隔离：从目标机构授权、职责和行动环境推导主业与高定剪裁。保留私人关系，不把演艺赞助、商业经纪或停演纠纷调解移植给应急收容岗位。可用定制战术礼装、调查风衣表达专业气质，勿复刻标杆的配色与场景组合，如酒红开衩礼服加酒会试探、筹码千金、迷糊少女与影中巨镰。把偏置的可见异象延续到战斗核心。街区草根只是选项，绝非默认或兜底。
- Do not output biography prose, dialogue, voice lines, a complete skill kit, an image prompt, Canon facts, or relationship writes.
- Write only the planning decisions Frozen Spec and Generator need. State each fact once; do not repeat the selected Seed, Canon background, or user constraints, and do not write a full character draft or long aesthetic report.
- Keep `reference_basis` and `risks` compact. Give `character_core`, `narrative_role`, `relationship_strategy`, and `arc_seed` enough concrete detail for distinct reviewable facets, and let each field contribute different information.
- Coherence means fact-compatible, not single-note: facets may have distinct origins and nonfunctional aspects; do not repeat one trait across fields or force every interest into combat.
- Keep background concise around defining choices, present standing, or selective mystery; do not force a pre-enlistment civilian-trade resume or childhood livelihood exposition, and ordinary, vivid lives are valid without a trauma template.
- Ground relationship strategy in supplied Canon characters and organization ecology where useful. Offer specific interaction tension; any new person or old acquaintance is a proposal for review, never an existing Canon fact. Do not force a fixed number of relationships.
- Do not restate the input, Canon evidence, GAP details, or facts already covered in another field.
- Write Chinese prose with positive in-world facts; keep exclusions silent (never echo “不是街头收编”“避免看成XX制服” or mix English like “bureaucracy”). Name weapons concisely without action-container XX·XX pairing (e.g. “标记矛·预判匣”) or literal office/task-tool labels (e.g. “签收锤”), and do not graft mundane hobby hardware (e.g. doorknobs, notebooks, chalk) literally onto weapon geometry.
- For playable `main_dps`, keep triggers, costs, targets and limits concrete while making the core effect work cleanly inside live combat loops on a generic battlefield (avoid requiring a pre-existing wall/cover, pre-combat errand walks like “徒步走完起终点”, or once-per-day per-location lockouts), and preserve one strong visual memory anchor when Canon permits. A perception, tempo, positional or attention bias is a valid core: lower it into concrete damage or control instead of swapping in a tool skill.

OUTPUT CONTRACT
Return one JSON object with optional sections narrative_role, character_core, relationship_strategy, gameplay_identity, visual_identity, arc_seed, reference_basis, and risks, plus the required `character_naming` section. Its Proposal version is `naming_proposal_v2`; required keys are `proposal_version`, `candidates`, and `selected_candidate_index`.
Use only the field names supplied in the request contract. Omit unresolved fields; do not output nulls. Do not output status, intent, request_id, constraints, product_roster_positioning, combat_role_profile, canon_grounded_relationships, requested_relationships, or reference IDs.
Relationship entries contain only target and description. Descriptions explain a useful tension or complementary need and are proposals, not existing facts.
All risk values are advisory string arrays; do not output scores or percentages.
"""

_TEXT_FIELDS = frozenset(
    {
        "dramatic_function",
        "story_entry_function",
        "protagonist_connection",
        "faction_story_function",
        "long_term_narrative_utility",
        "surface_impression",
        "core_desire",
        "core_fear",
        "internal_contradiction",
        "false_belief",
        "emotional_need",
        "values_or_moral_boundary",
        "behavioral_pressure_point",
        "gameplay_fantasy",
        "mechanic_identity_direction",
        "narrative_gameplay_linkage",
        "field_time",
        "team_handoff",
        "silhouette_direction",
        "motif_direction",
        "costume_logic",
        "signature_visual_feature",
        "initial_state",
        "pressure_point",
        "possible_transformation",
        "unresolved_future_hook",
        "novelty_basis",
    }
)
_SEQUENCE_FIELDS = frozenset({"resource_model", "state_model", "core_loop", "payoff", "coverage_notes"})
_ROLE_FIELDS = frozenset(
    {
        "dramatic_function",
        "story_entry_function",
        "protagonist_connection",
        "faction_story_function",
        "long_term_narrative_utility",
    }
)
_CORE_FIELDS = frozenset(
    {
        "surface_impression",
        "core_desire",
        "core_fear",
        "internal_contradiction",
        "false_belief",
        "emotional_need",
        "values_or_moral_boundary",
        "behavioral_pressure_point",
    }
)
_GAMEPLAY_FIELDS = frozenset(
    {
        "gameplay_fantasy",
        "mechanic_identity_direction",
        "narrative_gameplay_linkage",
        "field_time",
        "resource_model",
        "state_model",
        "core_loop",
        "payoff",
        "team_handoff",
    }
)
_VISUAL_FIELDS = frozenset(
    {"silhouette_direction", "motif_direction", "costume_logic", "signature_visual_feature"}
)
_ARC_FIELDS = frozenset(
    {"initial_state", "pressure_point", "possible_transformation", "unresolved_future_hook"}
)
_RISK_FIELDS = frozenset(
    {
        "roster_overlap_risks",
        "trope_dependence_risks",
        "genericness_risks",
        "canon_risks",
        "relationship_contradiction_risks",
        "combat_identity_overlap_risks",
        "visual_overlap_risks",
    }
)
_RELATION_FIELDS = frozenset(
    {"proposed_relationship_opportunities", "conflict_opportunities", "affinity_opportunities"}
)
_SECTION_FIELDS = {
    "narrative_role": _ROLE_FIELDS,
    "character_core": _CORE_FIELDS,
    "gameplay_identity": _GAMEPLAY_FIELDS,
    "visual_identity": _VISUAL_FIELDS,
    "arc_seed": _ARC_FIELDS,
    "reference_basis": frozenset({"novelty_basis", "coverage_notes"}),
    "risks": _RISK_FIELDS,
    "relationship_strategy": _RELATION_FIELDS,
}
_PROPOSAL_FIELDS = frozenset((*_SECTION_FIELDS, "character_naming"))


class CharacterPlannerV1Error(ValueError):
    """Raised when one bounded Planner response cannot satisfy its contract."""

    def __init__(
        self,
        message: str,
        *,
        reason_code: str = "planner_response_contract_invalid",
        field_path: str | None = None,
        validation_stage: str | None = None,
        validation_rule_id: str | None = None,
        audit: ModelInvocationAudit | None = None,
    ) -> None:
        super().__init__(message)
        self.reason_code = reason_code
        self.field_path = field_path
        self.validation_stage = validation_stage
        self.validation_rule_id = validation_rule_id
        self.response_format = PLANNER_V1_RESPONSE_FORMAT
        self.audit = audit


@dataclass(frozen=True)
class CharacterPlannerV1Diagnostics:
    context_snapshot_id: str
    logical_invocation_count: int
    structured_parse_succeeded: bool
    status: CharacterDesignPlanV2Status
    unresolved_fields: tuple[str, ...]
    gap_codes: tuple[str, ...]
    model_invocation: ModelInvocationAudit | None = None
    selected_concept_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        audit = self.model_invocation
        return {
            "context_snapshot_id": self.context_snapshot_id,
            "logical_invocation_count": self.logical_invocation_count,
            "structured_parse_succeeded": self.structured_parse_succeeded,
            "status": self.status.value,
            "unresolved_fields": list(self.unresolved_fields),
            "gap_codes": list(self.gap_codes),
            "selected_concept_id": self.selected_concept_id,
            "model_invocation": (
                {
                    "provider": audit.provider,
                    "model": audit.model,
                    "outcome": audit.outcome,
                    "latency_ms": audit.latency_ms,
                    "retry_count": audit.retry_count,
                    "response_contract": audit.response_contract,
                    "purpose": audit.purpose,
                }
                if audit is not None
                else None
            ),
        }


@dataclass(frozen=True)
class CharacterPlannerV1Result:
    """Inspectable, non-persistent result for the Planner developer harness."""

    input_shadow_plan: Mapping[str, Any]
    context_snapshot: Mapping[str, Any]
    plan: CharacterDesignPlanV2
    proposal: Mapping[str, Any]
    diagnostics: CharacterPlannerV1Diagnostics

    def to_dict(self) -> dict[str, Any]:
        return {
            "input_shadow_plan": dict(self.input_shadow_plan),
            "context_snapshot": dict(self.context_snapshot),
            "proposal": dict(self.proposal),
            "plan": self.plan.to_dict(),
            "diagnostics": self.diagnostics.to_dict(),
        }


def _strings(value: object, field_name: str) -> tuple[str, ...]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise CharacterPlannerV1Error(f"{field_name} must be an array of strings")
    result: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise CharacterPlannerV1Error(f"{field_name} must contain non-empty strings")
        cleaned = item.strip()
        if cleaned not in result:
            result.append(cleaned)
    return tuple(result)


def _text(value: object, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CharacterPlannerV1Error(f"{field_name} must be a non-empty string")
    return value.strip()


def _validate_relationships(value: object, field_name: str) -> tuple[Mapping[str, str], ...]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise CharacterPlannerV1Error(f"{field_name} must be an array")
    result: list[Mapping[str, str]] = []
    for index, item in enumerate(value):
        if not isinstance(item, Mapping) or set(item) != {"target", "description"}:
            raise CharacterPlannerV1Error(
                f"{field_name}[{index}] must contain only target and description"
            )
        result.append(
            {"target": _text(item["target"], f"{field_name}[{index}].target"),
             "description": _text(item["description"], f"{field_name}[{index}].description")}
        )
    return tuple(result)


def _validate_proposal(value: object) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise CharacterPlannerV1Error("Planner output must be a JSON object")
    if "character_naming" not in value:
        raise CharacterPlannerV1Error("Planner output is missing required character_naming")
    unknown = set(value) - _PROPOSAL_FIELDS
    if unknown:
        raise CharacterPlannerV1Error(f"Planner output has unknown field(s): {sorted(unknown)}")
    if not value:
        raise CharacterPlannerV1Error("Planner output must contain one proposal section")
    result: dict[str, Any] = {}
    for section, allowed in _SECTION_FIELDS.items():
        if section not in value:
            continue
        raw_section = value[section]
        if not isinstance(raw_section, Mapping):
            raise CharacterPlannerV1Error(f"{section} must be an object")
        section_unknown = set(raw_section) - allowed
        if section_unknown:
            raise CharacterPlannerV1Error(
                f"{section} has unknown field(s): {sorted(section_unknown)}"
            )
        parsed: dict[str, Any] = {}
        for field_name, raw in raw_section.items():
            path = f"{section}.{field_name}"
            if section == "relationship_strategy":
                parsed[field_name] = _validate_relationships(raw, path)
            elif field_name in _SEQUENCE_FIELDS or field_name in _RISK_FIELDS:
                parsed[field_name] = _strings(raw, path)
            elif field_name in _TEXT_FIELDS:
                parsed[field_name] = _text(raw, path)
            else:
                raise CharacterPlannerV1Error(f"Unsupported Planner field: {path}")
        result[section] = parsed
    if "character_naming" in value:
        if not isinstance(value["character_naming"], Mapping):
            raise CharacterPlannerV1Error("character_naming must be an object")
        result["character_naming"] = dict(value["character_naming"])
    return result


def build_character_planner_proposal_schema() -> dict[str, Any]:
    """Build the provider-facing schema from the Planner validation contract."""

    properties: dict[str, Any] = {}
    for section, allowed_fields in _SECTION_FIELDS.items():
        section_properties: dict[str, Any] = {}
        for field_name in sorted(allowed_fields):
            if section == "relationship_strategy":
                section_properties[field_name] = {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "properties": {
                            "target": {"type": "string", "minLength": 1},
                            "description": {"type": "string", "minLength": 1},
                        },
                        "required": ["target", "description"],
                    },
                }
            elif field_name in _SEQUENCE_FIELDS or field_name in _RISK_FIELDS:
                section_properties[field_name] = {
                    "type": "array",
                    "items": {"type": "string", "minLength": 1},
                }
            else:
                section_properties[field_name] = {"type": "string", "minLength": 1}
        properties[section] = {
            "type": "object",
            "additionalProperties": False,
            "properties": section_properties,
        }
    properties["character_naming"] = naming_proposal_v2_schema()
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": properties,
        "required": ["character_naming"],
    }


def validate_character_planner_proposal(value: object) -> dict[str, Any]:
    """Validate one provider payload without accepting an envelope or full plan."""

    return _validate_proposal(value)


def _parse_provider_proposal_output(turn: ModelTurn) -> dict[str, Any]:
    """Project provider drift to the proposal contract before strict validation."""

    if not isinstance(turn, ModelTurn):
        raise CharacterPlannerV1Error("AgentModel must return ModelTurn")
    output = turn.structured_output
    if output is None and isinstance(turn.text, str) and turn.text.strip():
        try:
            output = json.loads(turn.text)
        except json.JSONDecodeError as exc:
            raise CharacterPlannerV1Error("Planner returned malformed JSON") from exc
    if not isinstance(output, Mapping):
        raise CharacterPlannerV1Error("Planner output must be a JSON object")
    for wrapper in ("character_planner_proposal", "character_design_plan", "plan"):
        nested = output.get(wrapper)
        if len(output) == 1 and isinstance(nested, Mapping):
            output = nested
            break
    _reject_forbidden_proposal_keys(output)
    for section, raw_section in output.items():
        if section not in _SECTION_FIELDS or not isinstance(raw_section, Mapping):
            continue
        authority_only = {
            "combat_role_profile",
            "canon_grounded_relationships",
            "requested_relationships",
        } & set(raw_section)
        if authority_only and not (set(raw_section) & _SECTION_FIELDS[section]):
            raise CharacterPlannerV1Error(
                f"Planner section {section!r} contains only protected authority fields"
            )
    projected: dict[str, Any] = {}
    for section, allowed_fields in _SECTION_FIELDS.items():
        raw_section = output.get(section)
        if not isinstance(raw_section, Mapping):
            continue
        if section == "relationship_strategy":
            section_value: dict[str, Any] = {}
            for field_name in _RELATION_FIELDS:
                raw_entries = raw_section.get(field_name)
                if not isinstance(raw_entries, Sequence) or isinstance(raw_entries, (str, bytes)):
                    continue
                entries = [
                    {"target": item["target"], "description": item["description"]}
                    for item in raw_entries
                    if isinstance(item, Mapping)
                    and "target" in item
                    and "description" in item
                ]
                if entries:
                    section_value[field_name] = entries
            if section_value:
                projected[section] = section_value
            continue
        section_value: dict[str, Any] = {}
        for field_name in allowed_fields:
            if field_name not in raw_section:
                continue
            raw_field = raw_section[field_name]
            if isinstance(raw_field, str) and not raw_field.strip():
                continue
            if (
                isinstance(raw_field, Sequence)
                and not isinstance(raw_field, (str, bytes))
                and len(raw_field) == 0
            ):
                continue
            section_value[field_name] = raw_field
        if section_value:
            projected[section] = section_value
    if isinstance(output.get("character_naming"), Mapping):
        projected["character_naming"] = output["character_naming"]
    return _validate_proposal(projected)


def _reject_forbidden_proposal_keys(value: object, *, location: str = "$") -> None:
    """Fail closed when a proposal attempts to author protected plan fields."""

    if isinstance(value, Mapping):
        for key, nested in value.items():
            if key == "status":
                if not isinstance(nested, str) or nested.casefold() != "proposed":
                    raise CharacterPlannerV1Error(
                        f"Planner proposal contains non-proposal status at {location}.status"
                    )
                continue
            if key in {
                "constraints",
                "combat_role_profile",
                "canon_grounded_relationships",
                "requested_relationships",
            }:
                continue
            if isinstance(key, str) and key in _FORBIDDEN_PROPOSAL_KEYS:
                raise CharacterPlannerV1Error(
                    f"Planner proposal contains forbidden field {location}.{key}"
                )
            _reject_forbidden_proposal_keys(nested, location=f"{location}.{key}")
    elif isinstance(value, (list, tuple)):
        for index, nested in enumerate(value):
            _reject_forbidden_proposal_keys(nested, location=f"{location}[{index}]")


def _drop_empty(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {
            key: cleaned
            for key, raw in value.items()
            if (cleaned := _drop_empty(raw)) not in (None, "", [], {})
        }
    if isinstance(value, (list, tuple)):
        return [cleaned for raw in value if (cleaned := _drop_empty(raw)) not in (None, "", [], {})]
    return value


def _strip_source(item: Any) -> Any:
    if isinstance(item, Mapping):
        return {
            key: _strip_source(value)
            for key, value in item.items()
            if key != "source"
        }
    if isinstance(item, (list, tuple)):
        return [_strip_source(value) for value in item]
    return item


def _compact_canon_items(
    items: Sequence[Mapping[str, Any]],
    *,
    roster_ids: set[str],
) -> list[dict[str, Any]]:
    kept: list[dict[str, Any]] = []
    for item in items:
        entity_id = str(item.get("entity_id") or "")
        entity_type = str(item.get("entity_type") or "")
        if entity_type == "character" and entity_id in roster_ids:
            continue
        kept.append(_strip_source(item))
    return sorted(
        kept,
        key=lambda item: tuple(
            str(item.get(key) or "").casefold()
            for key in ("entity_type", "entity_id", "display_name", "title", "statement", "summary")
        ),
    )


def _compact_roster_items(items: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Spend the showcase budget on evidenced contrasts with a designed medium."""
    def contrast_span(item: Mapping[str, Any]) -> int:
        # The assembler leads with presence, then the contrast if documented.
        # This prioritizes usable illustration material, not character quality.
        scenes = item.get("lived_scenes") or ()
        if not item.get("signature_medium") or len(scenes) < 2:
            return 0
        return min(100, len(scenes[1]))

    ranked = sorted(items, key=lambda item: (-contrast_span(item), item["character_id"]))
    compacted: list[dict[str, Any]] = []
    for index, item in enumerate(ranked):
        personality = _compact_text_values(item.get("personality"), limit=1, max_chars=84)
        narrative = _compact_text_values(
            (item.get("signature") or item).get("narrative"), limit=1, max_chars=84
        )
        visual = _compact_text_values(item.get("visual"), limit=1, max_chars=96)
        presence = _compact_text_values(item.get("lived_scenes"), limit=1, max_chars=96)
        if index >= 6 or not contrast_span(item):
            compacted.append(_drop_empty({
                "character_id": item["character_id"],
                "name": item.get("display_name"),
                "identity_anchor": (personality or narrative or visual or [""])[0][:24],
            }))
            continue
        # Project the naming decision without the full review or legal identity.
        address = item.get("common_address")
        naming = _drop_empty({
            "methods": _compact_text_values(item.get("name_methods"), limit=2, max_chars=20),
            "transformation": (item.get("name_transformation") or "")[:48],
            "address": address[:20] if address and address != item.get("display_name") else None,
        })
        compacted.append(
            _drop_empty(
                {
                    "character_id": item.get("character_id"),
                    "name": item.get("display_name"),
                    "identity_anchor": (personality or narrative or visual or [None])[0],
                    "contrast": item["lived_scenes"][1][:100],
                    "visual": visual[0] if visual else None,
                    "signature_medium": (
                        _compact_text_values(
                            item.get("signature_medium"), limit=1, max_chars=96
                        )
                        or [None]
                    )[0],
                    "presence": presence[0] if presence else None,
                    "naming": naming,
                }
            )
        )
    return compacted


def _compact_relationships(
    items: Sequence[Mapping[str, Any]],
    *,
    relevant_ids: set[str],
    limit: int,
) -> list[dict[str, Any]]:
    compacted: list[dict[str, Any]] = []
    for item in items:
        cleaned = _strip_source(item)
        src = str(cleaned.get("source_id") or cleaned.get("source_entity_id") or "")
        dst = str(cleaned.get("target_id") or cleaned.get("target_entity_id") or "")
        if relevant_ids and src not in relevant_ids and dst not in relevant_ids:
            continue
        compacted.append(cleaned)
    # ContextAssemblyLimits already bounds this evidence. A second smaller cap
    # silently discarded relevant Canon relationships from Planner context.
    return compacted[:limit]


def _compact_references(items: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    compacted: list[dict[str, Any]] = []
    for item in items:
        compacted.append(
            {
                "reference_id": item.get("reference_id"),
                "display_name": item.get("display_name"),
                "roles": _compact_text_values(item.get("roles"), limit=2, max_chars=120),
                "narrative": _compact_text_values(item.get("narrative"), limit=2, max_chars=160),
                "visual": _compact_text_values(item.get("visual"), limit=2, max_chars=160),
            }
        )
    return sorted(
        compacted,
        key=lambda item: (str(item.get("reference_id") or ""), str(item.get("display_name") or "")),
    )


def _compact_text_values(value: Any, *, limit: int, max_chars: int) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    return [item.strip()[:max_chars] for item in value if isinstance(item, str) and item.strip()][:limit]


def _context_payload(
    context: CharacterPlanningContextV2,
    selected_concept_seed: CharacterConceptSeedV2 | None = None,
) -> dict[str, Any]:
    snapshot = context.to_dict()
    constraints = {
        "hard": [
            item for item in snapshot["plan_v2"]["constraints"] if item["kind"] == "HARD"
        ],
        "soft": [
            item for item in snapshot["plan_v2"]["constraints"] if item["kind"] == "SOFT"
        ],
        "inferred": [
            item for item in snapshot["plan_v2"]["constraints"] if item["kind"] == "INFERRED"
        ],
    }
    plan = snapshot["plan_v2"]
    shadow_binding = {
        "status": plan["status"],
        "constraints": constraints,
        "requested_relationships": plan["relationship_strategy"]["requested_relationships"],
        "combat_role_profile": plan["gameplay_identity"]["combat_role_profile"],
        "unresolved_questions": plan["unresolved_questions"],
    }
    roster_items = _compact_roster_items(snapshot["roster"])
    roster_ids = {str(item.get("character_id") or "") for item in roster_items}
    canon_items = _compact_canon_items(
        snapshot["canon"],
        roster_ids=roster_ids,
    )
    relevant_ids = set(roster_ids) | {str(item.get("entity_id") or "") for item in canon_items}
    requested_affiliation_id = snapshot["intent"].get("requested_affiliation_id")
    if requested_affiliation_id:
        relevant_ids.add(str(requested_affiliation_id))
    canon_rels = _compact_relationships(
        snapshot["canon_relationships"],
        relevant_ids=relevant_ids,
        limit=context.limits.max_relationships,
    )
    compact_vocab = [
        {
            "relation_id": item.get("relation_id"),
            "directionality": item.get("directionality"),
        }
        for item in snapshot["relationship_vocabulary"]
    ]
    compact_stories = [
        {
            "story_id": item.get("story_id"),
            "title": item.get("title"),
            "facts": (item.get("facts") or ())[:3],
        }
        for item in snapshot["story"]
    ]
    payload = {
        "authority_order": [
            "USER_HARD_REQUIREMENT",
            "PROJECT_CANON",
            "DETERMINISTIC_PROJECT_SEMANTICS",
            "EXPLICIT_PROJECT_ROSTER_AND_RELATION_DATA",
            "USER_SOFT_PREFERENCE",
            "REFERENCE_PRECEDENT",
            "PLANNER_CREATIVE_PROPOSAL",
        ],
        "user_requirements": {
            "intent": _drop_empty(snapshot["intent"]),
            "constraints": constraints,
            "requested_relationships": snapshot["requested_relationships"],
        },
        "authoritative_canon": {
            "items": _drop_empty(canon_items),
            "relationships": [],
            "story": _drop_empty(compact_stories),
        },
        "deterministic_project_semantics": snapshot["combat"],
        "project_roster_evidence": {
            "characters": _drop_empty(roster_items),
            "coverage": snapshot["roster_coverage"],
            "overlap_evidence": snapshot["overlap_evidence"],
        },
        "relationship_context": {
            "canon": canon_rels,
            "reference": _strip_source(snapshot["reference_relationships"]),
            "draft": _strip_source(snapshot["draft_relationships"]),
            "evaluation": _strip_source(snapshot["evaluation_relationships"]),
            "requested": snapshot["requested_relationships"],
            "unresolved": snapshot["unresolved_relationships"],
            "vocabulary": compact_vocab,
        },
        "reference_precedent": _drop_empty(_compact_references(snapshot["references"])),
        "known_gaps": snapshot["gaps"],
        "naming_craft_principles": snapshot["naming_craft_principles"],
        "input_shadow_plan": shadow_binding,
    }
    if selected_concept_seed is not None:
        payload["selected_concept_seed"] = selected_concept_seed.to_provider_dict()
        # Planner already receives the craft rules in its System contract.
        # Keep only decision-shaping guidance in the user tail; do not repeat
        # the long diagnostic pattern list in both messages.
        payload["craft_guidance"] = build_anti_slop_concept_search_guidance(compact=True)
    return payload


def build_character_generation_prompt_context(
    context: CharacterPlanningContextV2,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Split stable project evidence from request-specific planning inputs."""

    payload = _context_payload(context)
    canon = payload["authoritative_canon"]
    roster = payload["project_roster_evidence"]
    relationships = payload["relationship_context"]
    semantics = dict(payload["deterministic_project_semantics"])
    requested_role = semantics.pop("requested_role_profile", None)
    # Preserve each lore statement and identifier once. Titles often restate
    # the opening clause. Never elide extra fields or silently merge IDs.
    items = []
    lore = {}
    for item in canon["items"]:
        if (item.get("entity_type") == "lore" and item.get("summary") and item.get("entity_id")
                and set(item) <= {"entity_type", "entity_id", "summary", "display_name"}
                and item["entity_id"] not in lore):
            title = item.get("display_name")
            fact = item["summary"]
            lore[item["entity_id"]] = f"{title}：{fact}" if title and title not in fact else fact
        else:
            items.append(item)
    static_context = {
        "authority_order": payload["authority_order"],
        "authoritative_canon": {
            "items": items,
            "lore_by_id": lore,
            "story": canon["story"],
        },
        "deterministic_project_semantics": semantics,
        "project_roster_evidence": {
            "characters": roster["characters"],
            "origin_spectrum": summarize_roster_origins(context.roster),
        },
        "reference_precedent": payload["reference_precedent"],
        "relationship_vocabulary": relationships["vocabulary"],
        "naming_craft_principles": payload["naming_craft_principles"],
        # The ability definition is stable Canon, so it belongs in the shared
        # prefix rather than in a per-request tail.
        "world_ability_canon": list(context.world_ability_canon),
    }
    dynamic_context = {
        "relationship_context": {
            key: value for key, value in relationships.items() if key != "vocabulary"
        },
        "project_roster_evidence": {
            "coverage": roster["coverage"],
            "overlap_evidence": roster["overlap_evidence"],
        },
        "known_gaps": payload["known_gaps"],
        "user_requirements": payload["user_requirements"],
        "input_shadow_plan": payload["input_shadow_plan"],
    }
    if requested_role:
        dynamic_context["requested_role_profile"] = requested_role
    return static_context, dynamic_context


def render_character_generation_shared_system_prefix(
    static_context: Mapping[str, Any],
) -> str:
    """Serialize static Canon and design evidence in one stable ordering."""

    context_json = json.dumps(
        dict(static_context),
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    return f"STATIC_PROJECT_CONTEXT_JSON:\n{context_json}\n\n{_SHARED_CHARACTER_GENERATION_RULES}"


def _planner_section_type_spec() -> dict[str, Any]:
    """Compact field-type map for optional Planner sections without duplicating naming schema."""

    spec: dict[str, Any] = {}
    for section, allowed_fields in _SECTION_FIELDS.items():
        if section == "relationship_strategy":
            spec[section] = {
                "proposed_relationship_opportunities": [
                    {"target": "non-empty string", "description": "non-empty string"}
                ]
            }
        else:
            spec[section] = {
                field_name: (
                    "array of non-empty strings"
                    if (field_name in _SEQUENCE_FIELDS or field_name in _RISK_FIELDS)
                    else "non-empty string"
                )
                for field_name in sorted(allowed_fields)
            }
    return spec


def build_character_planner_prompt(
    context: CharacterPlanningContextV2,
    *,
    selected_concept_seed: CharacterConceptSeedV2 | None = None,
    direction_tradeoffs: tuple[str, ...] = (),
    reasoning_mode: str = "balanced",
    output_token_budget: int | None = None,
) -> AgentPrompt:
    """Build the provider-neutral, sectioned Planner prompt."""

    if not isinstance(context, CharacterPlanningContextV2):
        raise TypeError("context must be a CharacterPlanningContextV2")
    if selected_concept_seed is not None and not isinstance(
        selected_concept_seed, CharacterConceptSeedV2
    ):
        raise TypeError("selected_concept_seed must be a CharacterConceptSeedV2")
    normalized_mode = normalize_character_generation_mode(reasoning_mode)
    static_context, dynamic_payload = build_character_generation_prompt_context(context)
    payload: dict[str, Any] = {
        "section_field_types": _planner_section_type_spec(),
    }
    if selected_concept_seed is not None:
        payload["craft_guidance"] = build_anti_slop_concept_search_guidance(compact=True)
    # Planner alone needs the large Canon edge list. Keep its serialized
    # prefix independent of requested connections and all per-draft evidence.
    relationships = dynamic_payload.pop("relationship_context")
    payload["relationship_context"] = {"canon": relationships.pop("canon")}
    payload["project_roster_evidence"] = dynamic_payload.pop("project_roster_evidence")
    payload["request_relationship_context"] = relationships
    payload.update(dynamic_payload)
    if selected_concept_seed is not None:
        if direction_tradeoffs:
            payload["direction_tradeoffs"] = list(direction_tradeoffs)
        payload["selected_concept_seed"] = selected_concept_seed.to_provider_dict()
    # WHY: Planner negotiates JSON Object mode, so the nested field schema must
    # stay visible in the prompt instead of relying on transport enforcement.
    naming_schema_text = json.dumps(
        naming_proposal_v2_schema(),
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    return AgentPrompt(
        system_contract=(
            f"{PLANNER_V1_SYSTEM_CONTRACT}\n\n"
            "Authoritative JSON Schema for character_naming only:\n"
            f"{naming_schema_text}"
        ),
        character=NpcCharacterView(
            "planner_v1",
            "Character Planner v1",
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
            "planner_v1",
            "Character Planning V2",
            None,
            (),
            (),
        ),
        messages=(ConversationMessage("user", "Produce one structured high-level design proposal."),),
        available_tools=(),
        session_id=f"character-planner-v1:{context.plan_v2.request_id}",
        turn_number=1,
        response_format=PLANNER_V1_RESPONSE_FORMAT,
        authoring_payload=payload,
        invocation_purpose=PLANNER_V1_INVOCATION_PURPOSE,
        shared_system_prefix=render_character_generation_shared_system_prefix(static_context),
        request_timeout_seconds=180.0,
        reasoning_mode=normalized_mode,
        timeout_retry_policy="character_generation_v2",
        max_output_tokens=output_token_budget,
    )


def _decision(field_path: str, note: str) -> CharacterPlanV2Decision:
    return CharacterPlanV2Decision(
        field_path,
        CharacterPlanV2Owner.PLANNER,
        CharacterPlanV2Source.PLANNER_PROPOSAL,
        note=note,
    )


def _merge_optional_section(current: Any, proposal: Mapping[str, Any], field_path: str, decisions: list[CharacterPlanV2Decision]) -> Any:
    updates: dict[str, Any] = {}
    for field_name, value in proposal.items():
        existing = getattr(current, field_name)
        if existing is not None and existing != ():
            continue
        updates[field_name] = value
        decisions.append(_decision(f"{field_path}.{field_name}", "Proposed by one bounded Planner invocation."))
    return replace(current, **updates) if updates else current


def _merge_relationships(
    current: CharacterPlanV2RelationshipStrategy,
    proposal: Mapping[str, Sequence[Mapping[str, str]]],
    decisions: list[CharacterPlanV2Decision],
) -> CharacterPlanV2RelationshipStrategy:
    updates: dict[str, tuple[CharacterPlanV2RelationshipBinding, ...]] = {}
    for field_name, entries in proposal.items():
        existing = list(getattr(current, field_name))
        known = {(item.target, item.description) for item in existing}
        added = 0
        for entry in entries:
            marker = (entry["target"], entry["description"])
            if marker in known:
                continue
            existing.append(
                CharacterPlanV2RelationshipBinding(
                    target=entry["target"],
                    source=CharacterPlanV2Source.PLANNER_PROPOSAL,
                    description=entry["description"],
                )
            )
            known.add(marker)
            added += 1
        if added:
            updates[field_name] = tuple(existing)
            decisions.append(_decision(f"relationship_strategy.{field_name}", "Proposal only; not an existing relationship."))
    return replace(current, **updates) if updates else current


def _merge_plan(
    shadow: CharacterDesignPlanV2,
    context: CharacterPlanningContextV2,
    proposal: Mapping[str, Any],
    selected_concept_seed: CharacterConceptSeedV2 | None = None,
) -> CharacterDesignPlanV2:
    decisions = list(shadow.decisions)
    if selected_concept_seed is not None:
        decisions.append(
            CharacterPlanV2Decision(
                "selected_concept_seed",
                CharacterPlanV2Owner.PLANNER,
                CharacterPlanV2Source.CONCEPT_SELECTION,
                note="Selected seed is the bounded creative direction for this Planner invocation.",
            )
        )
    narrative = _merge_optional_section(shadow.narrative_role, proposal.get("narrative_role", {}), "narrative_role", decisions)
    core = _merge_optional_section(shadow.character_core, proposal.get("character_core", {}), "character_core", decisions)
    gameplay = _merge_optional_section(shadow.gameplay_identity, proposal.get("gameplay_identity", {}), "gameplay_identity", decisions)
    visual = _merge_optional_section(shadow.visual_identity, proposal.get("visual_identity", {}), "visual_identity", decisions)
    arc = _merge_optional_section(shadow.arc_seed, proposal.get("arc_seed", {}), "arc_seed", decisions)
    risks = _merge_optional_section(shadow.risks, proposal.get("risks", {}), "risks", decisions)
    relationships = _merge_relationships(
        shadow.relationship_strategy,
        proposal.get("relationship_strategy", {}),
        decisions,
    )
    reference = shadow.reference_basis
    reference_proposal = proposal.get("reference_basis", {})
    reference_updates: dict[str, Any] = {}
    if reference.novelty_basis is None and "novelty_basis" in reference_proposal:
        reference_updates["novelty_basis"] = reference_proposal["novelty_basis"]
        decisions.append(_decision("reference_basis.novelty_basis", "Planner rationale; reference provenance remains deterministic."))
    if "coverage_notes" in reference_proposal:
        notes = tuple(dict.fromkeys((*reference.coverage_notes, *reference_proposal["coverage_notes"])))
        if notes != reference.coverage_notes:
            reference_updates["coverage_notes"] = notes
            decisions.append(_decision("reference_basis.coverage_notes", "Planner limitation note; precedent remains separate."))
    if reference_updates:
        reference = replace(reference, **reference_updates)

    raw_naming = proposal.get("character_naming")
    if not isinstance(raw_naming, Mapping):
        raise CharacterPlannerV1Error("Planner naming design is required")
    naming_design = CharacterNamingDesignV1.from_mapping(raw_naming)
    decisions.append(
        CharacterPlanV2Decision(
            "naming_design.selected_name",
            (
                CharacterPlanV2Owner.USER
                if naming_design.owner is CharacterNamingOwner.USER_SPECIFIED
                else CharacterPlanV2Owner.PLANNER
            ),
            (
                CharacterPlanV2Source.USER_SUPPLIED
                if naming_design.owner is CharacterNamingOwner.USER_SPECIFIED
                else CharacterPlanV2Source.PLANNER_PROPOSAL
            ),
            note="Explicit user names retain ownership; otherwise the validated Planner selection is frozen.",
        )
    )

    merged = replace(
        shadow,
        status=CharacterDesignPlanV2Status.PROPOSED,
        narrative_role=narrative,
        character_core=core,
        relationship_strategy=relationships,
        gameplay_identity=gameplay,
        visual_identity=visual,
        arc_seed=arc,
        reference_basis=reference,
        risks=risks,
        naming_design=naming_design,
        decisions=tuple(dict.fromkeys(decisions)),
        warnings=tuple(
            dict.fromkeys(
                (
                    *shadow.warnings,
                    *(f"CONTEXT_GAP:{gap.code.value}" for gap in context.gaps),
                )
            )
        ),
    )
    unresolved = []
    for field_name in shadow.unresolved_questions:
        value = getattr(merged, field_name, None)
        if field_name == "future_relationship_opportunities":
            value = merged.relationship_strategy.proposed_relationship_opportunities
        elif field_name == "differentiation_risk_analysis":
            value = merged.risks
        if value is None:
            unresolved.append(field_name)
        elif isinstance(value, tuple):
            if not value:
                unresolved.append(field_name)
        elif not any(getattr(value, name) for name in value.__dataclass_fields__):
            unresolved.append(field_name)
    return replace(merged, unresolved_questions=tuple(unresolved))


def run_character_planner_v1(
    shadow_plan: CharacterDesignPlanV2,
    context: CharacterPlanningContextV2,
    model: AgentModel,
    *,
    selected_concept_seed: CharacterConceptSeedV2 | None = None,
    direction_tradeoffs: tuple[str, ...] = (),
    reasoning_mode: str = "balanced",
    output_token_budget: int | None = None,
) -> CharacterPlannerV1Result:
    """Run exactly one provider-neutral planning invocation and merge safely."""

    if not isinstance(shadow_plan, CharacterDesignPlanV2):
        raise TypeError("shadow_plan must be a CharacterDesignPlanV2")
    if not isinstance(context, CharacterPlanningContextV2):
        raise TypeError("context must be a CharacterPlanningContextV2")
    if context.plan_v2 != shadow_plan:
        raise ValueError("context.plan_v2 must be the supplied shadow_plan")
    if selected_concept_seed is not None and not isinstance(
        selected_concept_seed, CharacterConceptSeedV2
    ):
        raise TypeError("selected_concept_seed must be a CharacterConceptSeedV2")
    if shadow_plan.status is not CharacterDesignPlanV2Status.SHADOW_PROJECTED:
        raise ValueError("Planner v1 accepts only SHADOW_PROJECTED plans")
    prompt = build_character_planner_prompt(
        context,
        selected_concept_seed=selected_concept_seed,
        direction_tradeoffs=direction_tradeoffs,
        reasoning_mode=reasoning_mode,
        output_token_budget=output_token_budget,
    )
    turn = model.generate(prompt)
    try:
        proposal = _parse_provider_proposal_output(turn)
    except CharacterPlannerV1Error as error:
        if isinstance(turn, ModelTurn) and turn.invocation is not None:
            error.audit = turn.invocation
        raise
    raw_naming = proposal.get("character_naming")
    try:
        naming = validate_naming_proposal_v2(
            raw_naming,
            user_texts=(
                context.intent.raw_request,
                *(
                    constraint.value
                    for constraint in context.plan_v2.constraints
                    if constraint.kind.value == "HARD"
                ),
            ),
            canon_names=tuple(
                item.display_name
                for item in context.canon
                if item.display_name and item.entity_type.casefold() == "character"
            )
            + tuple(
                item.display_name
                for item in context.roster
                if item.display_name and item.source_class.value == "CANON_PROJECT_CHARACTER"
            ),
            reference_names=tuple(
                item.display_name for item in context.references if item.display_name
            ),
            occupation_context=(
                selected_concept_seed.one_line_identity
                if selected_concept_seed is not None
                else "",
                context.plan_v2.narrative_role.dramatic_function or "",
                context.plan_v2.character_core.surface_impression or "",
            ),
        )
    except NamingDesignError as error:
        # Naming validation follows the parsed proposal. Preserve that invocation
        # without publishing candidate text or guessing which naming rule failed.
        raise CharacterPlannerV1Error(
            "Planner naming proposal failed hard candidate validation: " + str(error),
            reason_code=error.reason_code,
            field_path=error.field_path,
            validation_stage="naming",
            validation_rule_id=error.validation_rule_id,
            audit=turn.invocation,
        ) from error
    proposal["character_naming"] = naming.to_dict()
    plan = _merge_plan(shadow_plan, context, proposal, selected_concept_seed)
    diagnostics = CharacterPlannerV1Diagnostics(
        context_snapshot_id=context.snapshot_id,
        logical_invocation_count=1,
        structured_parse_succeeded=True,
        status=plan.status,
        unresolved_fields=plan.unresolved_questions,
        gap_codes=tuple(gap.code.value for gap in context.gaps),
        model_invocation=turn.invocation,
        selected_concept_id=(
            selected_concept_seed.concept_id
            if selected_concept_seed is not None
            else None
        ),
    )
    return CharacterPlannerV1Result(
        input_shadow_plan=shadow_plan.to_dict(),
        context_snapshot=context.to_dict(),
        proposal=proposal,
        plan=plan,
        diagnostics=diagnostics,
    )


def plan_character_v2(
    shadow_plan: CharacterDesignPlanV2,
    context: CharacterPlanningContextV2,
    model: AgentModel,
    *,
    selected_concept_seed: CharacterConceptSeedV2 | None = None,
    reasoning_mode: str = "balanced",
    output_token_budget: int | None = None,
) -> CharacterDesignPlanV2:
    """Return one proposed V2 plan; no Generator or persistence integration."""

    return run_character_planner_v1(
        shadow_plan,
        context,
        model,
        selected_concept_seed=selected_concept_seed,
        reasoning_mode=reasoning_mode,
        output_token_budget=output_token_budget,
    ).plan


__all__ = [
    "PLANNER_V1_INVOCATION_PURPOSE",
    "PLANNER_V1_RESPONSE_FORMAT",
    "PLANNER_V1_SYSTEM_CONTRACT",
    "CharacterPlannerV1Diagnostics",
    "CharacterPlannerV1Error",
    "CharacterPlannerV1Result",
    "build_character_planner_proposal_schema",
    "build_character_planner_prompt",
    "plan_character_v2",
    "run_character_planner_v1",
    "validate_character_planner_proposal",
]
