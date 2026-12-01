"""Opt-in multi-direction mechanic exploration for Combat Designer Stage A.

WHY this module exists: Stage A used to ask the provider for one complete concept
in a single shot. That shape encourages the model to reach for whatever pattern
feels familiar, which is how a whole cast ends up sharing one operating logic
(apply mark -> stack -> spend -> extra damage). This module adds an *optional*
two-call strategy: first propose 2-3 structurally different mechanic directions,
then expand the chosen one into the existing ``CombatSkillKitConceptIRV2``
contract that Stage B already consumes.

Design boundaries that keep this from becoming a parallel system:

- The single-shot path stays the production default. Nothing here runs unless a
  caller passes a ``MechanicExplorationPolicy`` explicitly.
- The five dimensions are creative guidance, not acceptance rules. A direction
  may answer only some of them, and no dimension may be satisfied by adding
  marks, stacks, resources or state machines for their own sake.
- There is no ranking. Selection is explicit (``selected_direction_id``) or
  positional (``auto_select="first"``). ``combat_concept_quality`` is never
  consulted here, because its thresholds are still uncalibrated.
- A direction may name mechanics the Runtime does not implement yet, but it must
  declare that through ``capability_gap``; the state is preserved end to end so
  nothing downstream can present an unimplemented mechanic as executable.
- The final concept is an ordinary ``CombatSkillKitConceptIRV2``. Stage B, the
  persistence layer and Canon constraints are untouched.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from agents.models import AgentPrompt, ConversationMessage

COMBAT_MECHANIC_DIRECTIONS = "combat_mechanic_directions/1"
MECHANIC_DIRECTIONS_SCHEMA_VERSION = COMBAT_MECHANIC_DIRECTIONS

# Mirrors the action references accepted by ``combat_skillkit_creative_ir``. Kept
# as a Literal so a direction cannot name an action the Runtime cannot express.
_ACTION_REFS = Literal[
    "basic_attack",
    "passive",
    "e",
    "q",
    "support",
    "r",
    "crystal_break",
    "partner_attack",
    "support_switch",
]

_DIRECTION_ID = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{1,39}$")]
_DIRECTION_NAME = Annotated[str, StringConstraints(min_length=1, max_length=24)]
_DESIGN_SUMMARY = Annotated[str, StringConstraints(min_length=1, max_length=220)]
_GAP_NOTE = Annotated[str, StringConstraints(min_length=1, max_length=220)]


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MechanicDirection(_StrictModel):
    """One candidate operating logic, deliberately smaller than a full concept.

    WHY so small: the point is to compare *play patterns* before any numeric or
    skill-slot commitment. Keeping each direction to a few sentences stops the
    exploration call from becoming a second full Stage A.
    """

    direction_id: _DIRECTION_ID
    working_name: _DIRECTION_NAME
    # 玩家决策：什么情况下必须改变操作。
    player_decision: _DESIGN_SUMMARY
    # 动作关系：参与因果链的动作，顺序即因果顺序。
    action_relations: list[_ACTION_REFS] = Field(min_length=2, max_length=5)
    relation_note: _DESIGN_SUMMARY
    # 收益与限制：为什么某些时机更值得使用，以及代价。
    payoff_and_limits: _DESIGN_SUMMARY
    # 团队协作：队友能主动利用什么机会。
    team_hook: _DESIGN_SUMMARY
    # 角色辨识度：人物特点如何改变动作或机制，而不只是技能名。
    identity_link: _DESIGN_SUMMARY
    capability_gap: Literal["runtime_supported", "requires_unimplemented_runtime"]
    gap_note: _GAP_NOTE | None = None

    @model_validator(mode="after")
    def validate_gap_declaration(self) -> "MechanicDirection":
        if self.capability_gap == "requires_unimplemented_runtime" and self.gap_note is None:
            raise ValueError("an unimplemented mechanic must declare gap_note")
        if self.capability_gap == "runtime_supported" and self.gap_note is not None:
            raise ValueError("gap_note is reserved for unimplemented mechanics")
        if len(set(self.action_relations)) != len(self.action_relations):
            raise ValueError("action_relations must not repeat an action")
        return self

    @property
    def requires_unimplemented_runtime(self) -> bool:
        return self.capability_gap == "requires_unimplemented_runtime"


class MechanicDirectionSet(_StrictModel):
    """The bounded exploration result: two or three directions, no ranking."""

    schema_version: Literal["combat_mechanic_directions/1"] = COMBAT_MECHANIC_DIRECTIONS
    directions: list[MechanicDirection] = Field(min_length=2, max_length=3)

    @model_validator(mode="after")
    def validate_unique_ids(self) -> "MechanicDirectionSet":
        ids = [direction.direction_id for direction in self.directions]
        if len(set(ids)) != len(ids):
            raise ValueError("direction IDs must be unique")
        return self


class MechanicExplorationError(ValueError):
    """Raised when an explicit exploration configuration cannot be honoured."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class MechanicExplorationPolicy:
    """Explicit opt-in switch for the exploration strategy.

    Absent by default, so the production single-shot Stage A is unchanged. The
    caller states how many directions to ask for and which one to finalize; no
    quality heuristic is involved in either decision.
    """

    direction_count: int = 3
    selected_direction_id: str | None = None
    # "first" keeps the run moving without judging quality; "none" forces the
    # caller to name a direction, which is what a human-in-the-loop UI would do.
    auto_select: Literal["first", "none"] = "first"
    max_output_tokens: int = 2048

    def __post_init__(self) -> None:
        if not 2 <= self.direction_count <= 3:
            raise MechanicExplorationError(
                "MECHANIC_EXPLORATION_COUNT_INVALID",
                "机制方向数量必须是 2 到 3。",
            )
        if self.auto_select == "none" and self.selected_direction_id is None:
            raise MechanicExplorationError(
                "MECHANIC_DIRECTION_SELECTION_REQUIRED",
                "auto_select='none' 时必须显式指定 selected_direction_id。",
            )
        if self.max_output_tokens < 256 or self.max_output_tokens > 8192:
            raise MechanicExplorationError(
                "MECHANIC_EXPLORATION_BUDGET_INVALID",
                "探索预算必须在 256 到 8192 tokens 之间。",
            )


EXPLORATION_SYSTEM_CONTRACT = """你在为「沿街」战斗系统构思核心机制方向。本阶段只产出可比较的玩法方向，不产出技能、数值或层数设计。

必须输出 2 到 3 个机制方向，且方向之间必须是不同的操作逻辑，而不是同一套逻辑换名字或换描述。

构思时参考以下五个维度。它们是思考提示，不是必须逐条填满的清单：
1. 玩家决策：什么局面会让玩家改变原本的操作顺序？
2. 动作关系：普攻、E、Q、支援等动作之间是否存在因果依赖，而不只是先后顺序？
3. 收益与限制：为什么某个时机使用技能更值得，代价是什么？
4. 团队协作：队友能主动利用什么机会？队友需要先做什么或避免做什么？
5. 角色辨识度：人物的性格、经历或身份如何改变实际动作或机制，而不只是技能名称？

硬性禁止：
- 不要为了满足上述维度而强行加入标记、层数、资源条、充能或复杂状态机。
- 不要把每个方向都写成「施加标记 → 积累层数 → 消耗层数 → 追加伤害」。
- 不要输出技能名列表、伤害数值、冷却时间或技能槽位分配。
- 不要让两个方向只在名称、元素或数值倾向上不同。

允许方向依赖当前 Runtime 尚未实现的机制，但必须在 capability_gap 标注 requires_unimplemented_runtime 并用 gap_note 说明缺什么能力。未标注的方向视为当前 Runtime 可实现。
"""

_USER_TURN_TEMPLATE = (
    "基于给定的角色人设与当前战斗配置，提出 {count} 个操作逻辑不同的核心机制方向。"
    "只提交方向集合，不要展开为完整技能设计。"
)


def build_exploration_prompt(
    *,
    character: Any,
    runtime: Any,
    authoring_payload: Mapping[str, Any],
    session_id: str,
    direction_count: int,
    max_output_tokens: int,
) -> AgentPrompt:
    """Build the exploration prompt over the existing provider-neutral payload.

    The payload is the same provenance-bearing structure Stage A already uses, so
    the provider sees identical character facts in both strategies.
    """

    return AgentPrompt(
        system_contract=EXPLORATION_SYSTEM_CONTRACT,
        character=character,
        runtime=runtime,
        messages=(
            ConversationMessage(
                "user", _USER_TURN_TEMPLATE.format(count=direction_count)
            ),
        ),
        available_tools=(),
        session_id=session_id,
        turn_number=1,
        response_format=COMBAT_MECHANIC_DIRECTIONS,
        invocation_purpose="combat_skillkit_mechanic_directions",
        max_output_tokens=max_output_tokens,
        authoring_payload=dict(authoring_payload),
    )


def build_direction_constraint(direction: MechanicDirection) -> str:
    """Render the chosen direction as a binding constraint for Stage A finalization.

    WHY a text constraint instead of a schema change: Stage A must keep emitting
    an ordinary ``CombatSkillKitConceptIRV2`` so Stage B, persistence and saved
    drafts stay compatible. The direction therefore travels as instruction, not as
    a new required field.
    """

    lines = [
        "本次核心概念必须在以下机制方向上定稿，不得改成另一套操作逻辑：",
        f"- 方向工作名：{direction.working_name}",
        f"- 玩家决策：{direction.player_decision}",
        f"- 动作因果（按因果顺序）：{' → '.join(direction.action_relations)}",
        f"- 动作关系说明：{direction.relation_note}",
        f"- 收益与限制：{direction.payoff_and_limits}",
        f"- 团队钩子：{direction.team_hook}",
        f"- 角色辨识度：{direction.identity_link}",
    ]
    if direction.requires_unimplemented_runtime:
        lines.append(
            f"- 能力缺口：该方向依赖当前 Runtime 尚未实现的能力（{direction.gap_note}）；"
            "仍然照此定稿，但不要把缺失能力伪装成已可实现的具体规则。"
        )
    lines.extend(
        [
            "",
            "定稿还必须新增 player_decision 字段，承接本方向的玩家决策：",
            f"- decision_point：写清玩家在什么局面下必须做选择，依据是「{direction.player_decision}」",
            '- alternatives：至少两项且 action 不得重复，每项都要写 opportunity_cost（放弃了什么）'
            "与 consequence（换来什么）",
            "- failure_case：写清选择失败或无法选择时的结果，不要留空",
            f'- source_direction_id：固定填写 "{direction.direction_id}"',
            "- player_decision 描述的是玩家承担不了的取舍，不要用层数、资源或标记去替代它。",
        ]
    )
    lines.append("允许在上述方向上调整措辞与细节，不允许换成另一种玩法结构。")
    return "\n".join(lines)


def direction_signature(direction: MechanicDirection) -> tuple[frozenset[str], str]:
    """Return the structural fingerprint used for duplicate *hints* only."""

    actions = frozenset(direction.action_relations)
    decision = _normalize(direction.player_decision)
    return actions, decision


def _normalize(text: str) -> str:
    return "".join(char for char in text.lower() if char.isalnum())


def find_duplicate_directions(
    directions: Sequence[MechanicDirection],
) -> list[dict[str, str]]:
    """Report directions that share the same operating logic.

    This is a structural warning, never a score and never a gate: it does not
    order candidates, does not pick a winner, and does not block generation. The
    caller may show it to a human reviewer, who remains the decision maker.
    """

    findings: list[dict[str, str]] = []
    for left_index in range(len(directions)):
        for right_index in range(left_index + 1, len(directions)):
            left, right = directions[left_index], directions[right_index]
            left_actions, left_decision = direction_signature(left)
            right_actions, right_decision = direction_signature(right)
            if left_actions != right_actions:
                continue
            if left_decision == right_decision:
                findings.append(
                    {
                        "code": "MECHANIC_DIRECTION_DUPLICATE",
                        "left": left.direction_id,
                        "right": right.direction_id,
                        "message": "两个方向使用同一组动作与同一玩家决策，属于同一操作逻辑。",
                    }
                )
                continue
            ratio = _bigram_similarity(left_decision, right_decision)
            if ratio >= 0.75:
                # NOTE: 0.75 未经过人工标注校准，因此只作为提示使用，不参与任何选择。
                findings.append(
                    {
                        "code": "MECHANIC_DIRECTION_NEAR_DUPLICATE",
                        "left": left.direction_id,
                        "right": right.direction_id,
                        "message": (
                            f"两个方向的动作集合相同且决策描述相似度 {ratio:.2f}"
                            "（阈值未校准，仅供参考）。"
                        ),
                    }
                )
    return findings


def _bigram_similarity(left: str, right: str) -> float:
    if not left or not right:
        return 0.0
    left_pairs = {left[index : index + 2] for index in range(len(left) - 1)}
    right_pairs = {right[index : index + 2] for index in range(len(right) - 1)}
    if not left_pairs or not right_pairs:
        return 0.0
    shared = left_pairs & right_pairs
    return len(shared) / len(left_pairs | right_pairs)


def select_direction(
    directions: Sequence[MechanicDirection],
    policy: MechanicExplorationPolicy,
) -> MechanicDirection:
    """Pick the direction to finalize, without any quality judgement.

    An explicit id wins. Otherwise ``auto_select="first"`` takes the first
    candidate in provider order, which is a deterministic default rather than a
    ranking. A missing explicit id fails closed so a typo cannot silently send a
    different direction to Stage B.
    """

    if policy.selected_direction_id is not None:
        for direction in directions:
            if direction.direction_id == policy.selected_direction_id:
                return direction
        available = ", ".join(direction.direction_id for direction in directions)
        raise MechanicExplorationError(
            "MECHANIC_DIRECTION_NOT_FOUND",
            f"指定的方向 {policy.selected_direction_id} 不在候选中：{available}",
        )
    if policy.auto_select == "first" and directions:
        return directions[0]
    raise MechanicExplorationError(
        "MECHANIC_DIRECTION_SELECTION_REQUIRED",
        "没有可用的机制方向可供选择。",
    )


def exploration_audit(
    direction_set: MechanicDirectionSet,
    selected: MechanicDirection,
    policy: MechanicExplorationPolicy,
    duplicate_findings: Sequence[Mapping[str, str]],
) -> dict[str, Any]:
    """Build the bounded, secret-free record stored beside the run.

    The audit states which directions existed, which one was chosen and why, so a
    reviewer can tell policy-driven selection apart from quality-driven ranking —
    the latter never happens here.
    """

    return {
        "schema_version": MECHANIC_DIRECTIONS_SCHEMA_VERSION,
        "direction_count": len(direction_set.directions),
        # Full direction bodies are kept so a reviewer (or a later UI surface) can
        # compare candidates without re-running the provider call.
        "directions": [
            direction.model_dump(mode="json") for direction in direction_set.directions
        ],
        "selected_direction_id": selected.direction_id,
        "selection_basis": (
            "EXPLICIT_ID" if policy.selected_direction_id is not None else "POSITIONAL_FIRST"
        ),
        "duplicate_findings": [dict(finding) for finding in duplicate_findings],
        "requires_unimplemented_runtime": selected.requires_unimplemented_runtime,
        "output_token_budget": policy.max_output_tokens,
    }


__all__ = [
    "COMBAT_MECHANIC_DIRECTIONS",
    "EXPLORATION_SYSTEM_CONTRACT",
    "MECHANIC_DIRECTIONS_SCHEMA_VERSION",
    "MechanicDirection",
    "MechanicDirectionSet",
    "MechanicExplorationError",
    "MechanicExplorationPolicy",
    "build_direction_constraint",
    "build_exploration_prompt",
    "direction_signature",
    "exploration_audit",
    "find_duplicate_directions",
    "select_direction",
]
