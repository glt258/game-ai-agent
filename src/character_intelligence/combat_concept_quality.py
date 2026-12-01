"""Deterministic, non-blocking quality diagnostics for Stage A skill concepts.

WHY this module exists: the existing layers answer two questions. The Stage A
schema answers "is this concept structurally legal", and ``mechanic_verification``
answers "can the compiled mechanic be replayed with trace evidence". Neither
answers a third question the project does not currently check: does this concept
ask the player to make a decision, does its mechanic have a real payoff/limit
shape, do the two loops differ in a way that could matter, and is there an
explainable link to the character.

WHAT this module deliberately is not:

- It never returns a score. A single number would imply "more structure is
  better" and would reward padding a concept with extra states, resources or
  steps. Callers receive findings, never grades.
- It never blocks. ``ConceptQualityReport.blocking`` is always ``False``; a
  structurally legal concept stays saveable no matter what this module reports.
- It never counts words. Character-name, profession-keyword or prop-mention
  frequency is not evidence of identity linkage, so identity checks read the
  declared identity and the rotation structure instead of prose statistics.
- It never decides whether a mechanic is *fun*. That needs player-facing
  evidence this repository does not have, so the module reports
  ``NOT_ASSESSABLE`` instead of guessing.

Levels, and why the distinction matters:

- ``DETERMINISTIC``: a structural fact the concept data proves, e.g. the two
  rotations contain the same actions in a different order.
- ``REVIEW_HINT``: a deterministic measurement whose *design meaning* still
  needs a human, e.g. a limitation that restates the payoff.
- ``NOT_ASSESSABLE``: the question cannot be answered from data at all. These
  are reported instead of being silently dropped, so a clean report is never
  mistaken for an approval.
"""

from __future__ import annotations

import csv
import io
from collections import Counter
from dataclasses import dataclass
from typing import Any, Literal, Mapping, Sequence

SCHEMA_VERSION = "combat_concept_quality/1"

FindingLevel = Literal["DETERMINISTIC", "REVIEW_HINT", "NOT_ASSESSABLE"]
Dimension = Literal["decision", "mechanic", "rotation", "identity"]
ALL_DIMENSIONS: tuple[Dimension, ...] = ("decision", "mechanic", "rotation", "identity")

# Action references that make a loop depend on something outside the character's
# own slots: a partner action, a support hand-off, or an attribute reaction.
# These are the only rotation entries that can express "react to the fight"
# rather than "press the next button"; basic_attack/e/q/support/r are self-owned.
INTERACTION_ACTIONS = frozenset({"partner_attack", "support_switch", "crystal_break"})

# Team roles whose declared purpose cannot be expressed without some interaction
# with allies. main_dps/sub_dps/control can legitimately be self-contained, so
# only these roles raise a mismatch hint.
ALLIED_ROLES = frozenset({"support", "healer", "defense"})

# Bilingual markers of a *state-dependent* condition. "after"/"后" are
# deliberately excluded: they usually describe a fixed sequence ("使用 E 后"),
# which is a timing statement rather than a decision the player reacts to.
CONDITION_MARKERS = (
    "当", "若", "如果", "命中", "消耗", "叠", "层",
    "when", "whenever", "while", "on ", "spend", "consum", "stack",
)

# Markers of a frequency/resource bound rather than a failure consequence.
FREQUENCY_LIMIT_MARKERS = (
    "冷却", "消耗", "每秒", "每", "最多", "上限", "概率", "充能", "一次", "持续",
    "cooldown", "cost", "per ", "once", "max", "cap", "chance", "duration",
)

# Markers of an actual adverse outcome the player can fail into.
FAILURE_MARKERS = (
    "失败", "落空", "未命中", "中断", "失去", "清空", "失效", "不能", "无法",
    "不再", "取消", "打断", "miss", "fails", "failing", "lost", "cleared",
    "expires", "cannot", "interrupt",
)


@dataclass(frozen=True)
class ConceptQualityFinding:
    """One advisory observation about a concept; never an error, never a grade."""

    finding_id: str
    dimension: Dimension
    level: FindingLevel
    field_paths: tuple[str, ...]
    message: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "finding_id": self.finding_id,
            "dimension": self.dimension,
            "level": self.level,
            "field_paths": list(self.field_paths),
            "message": self.message,
        }


@dataclass(frozen=True)
class ConceptQualityReport:
    """Non-blocking diagnostic report.

    ``blocking`` exists so callers can assert the contract instead of assuming
    it; it is always False and is not derived from the findings.
    """

    schema_version: str = SCHEMA_VERSION
    assessed_dimensions: tuple[Dimension, ...] = ()
    review_only_dimensions: tuple[Dimension, ...] = ()
    findings: tuple[ConceptQualityFinding, ...] = ()
    blocking: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "blocking": self.blocking,
            "assessed_dimensions": list(self.assessed_dimensions),
            "review_only_dimensions": list(self.review_only_dimensions),
            "findings": [finding.to_dict() for finding in self.findings],
        }

    def finding_ids(self) -> tuple[str, ...]:
        return tuple(finding.finding_id for finding in self.findings)

    def by_level(self, level: FindingLevel) -> tuple[ConceptQualityFinding, ...]:
        return tuple(finding for finding in self.findings if finding.level == level)


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _has_marker(text: str, markers: Sequence[str]) -> bool:
    lowered = text.lower()
    return any(marker in lowered for marker in markers)


def _bigrams(text: str) -> set[str]:
    compact = "".join(character for character in text.lower() if not character.isspace())
    if len(compact) < 2:
        return {compact} if compact else set()
    return {compact[index : index + 2] for index in range(len(compact) - 1)}


def _text_overlap(first: str, second: str) -> float:
    """Cheap containment ratio, used only to detect near-duplicate wording."""
    left, right = _bigrams(first), _bigrams(second)
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def _rotation_view(concept: Any) -> tuple[list[str], list[str]]:
    normal = [item for item in getattr(concept, "normal_rotation", ()) or ()]
    advanced = [item for item in getattr(concept, "advanced_rotation", ()) or ()]
    return normal, advanced


def _diagnose_rotation(concept: Any) -> list[ConceptQualityFinding]:
    """Compare the two loops structurally instead of by string inequality.

    A set-equal pair is a structural fact: the same actions appear in both loops.
    It is deliberately NOT treated as evidence that the loops play the same,
    because ordering decides which resource is available first, whether a state
    window is still open, and whether a condition can be satisfied at all. The
    finding states only what the data proves and names what a human must judge.

    NOTE: an earlier revision also flagged "the advanced loop adds exactly one
    self-owned action". That rule was removed. A single added or swapped action
    can change the whole payoff loop (it may be the only action that consumes a
    state or opens the window), so the finding could not separate padding from a
    real difference and only added noise.
    """
    normal, advanced = _rotation_view(concept)
    findings: list[ConceptQualityFinding] = []
    normal_set, advanced_set = set(normal), set(advanced)

    if normal_set == advanced_set and normal != advanced:
        # Distinguish a pure reordering from a change in repetition count: "only
        # the order differs" is false when one loop presses E twice and the other
        # once, and an inaccurate statement is worse than none.
        same_repetition = Counter(normal) == Counter(advanced)
        if same_repetition:
            detail = (
                "普通循环与进阶循环使用了完全相同的动作，只有排列顺序不同。"
                "顺序会改变资源先后、状态窗口是否仍然开启、以及条件能否满足，"
                "因此这不构成质量缺陷；两种排列是否真的带来不同打法需要人工判断。"
            )
        else:
            detail = (
                "普通循环与进阶循环使用的动作种类相同，但重复次数或排列不同。"
                "重复次数会改变资源收支、状态持续与循环长度，"
                "因此这不构成质量缺陷；这种差异是否带来不同打法需要人工判断。"
            )
        findings.append(
            ConceptQualityFinding(
                finding_id="ROTATION_ARRANGEMENT_ONLY_DIFFERENCE",
                dimension="rotation",
                level="DETERMINISTIC",
                field_paths=("normal_rotation", "advanced_rotation"),
                message=detail,
            )
        )
    elif normal_set == advanced_set:
        findings.append(
            ConceptQualityFinding(
                finding_id="ROTATION_IDENTICAL",
                dimension="rotation",
                level="DETERMINISTIC",
                field_paths=("normal_rotation", "advanced_rotation"),
                message="普通循环与进阶循环完全一致；结构校验本应拒绝该输入。",
            )
        )
    elif not normal_set - advanced_set and len(advanced_set - normal_set) == 1:
        # Recorded, not reported. See the NOTE in this function's docstring: a
        # single added action cannot be judged as padding or as a real change
        # from structure alone, so this case produces no finding.
        pass

    if not (normal_set | advanced_set) & INTERACTION_ACTIONS:
        findings.append(
            ConceptQualityFinding(
                finding_id="ROTATION_NO_INTERACTION_ACTION",
                dimension="rotation",
                level="REVIEW_HINT",
                field_paths=("normal_rotation", "advanced_rotation"),
                message=(
                    "两个循环都没有出现队友动作、支援切入或属性反应类动作，"
                    "循环完全由自身槽位构成。这可以是有意的纯自我循环，"
                    "但若设计声称依赖团队或战场时机，需要人工确认。"
                ),
            )
        )
    return findings


def _diagnose_decision(concept: Any) -> list[ConceptQualityFinding]:
    """Look for structural decision points without counting steps."""
    core = getattr(concept, "core_mechanic", None)
    trigger = _text(getattr(core, "trigger", ""))
    normal, advanced = _rotation_view(concept)
    findings: list[ConceptQualityFinding] = []

    if not _has_marker(trigger, CONDITION_MARKERS):
        if not (set(normal) | set(advanced)) & INTERACTION_ACTIONS:
            findings.append(
                ConceptQualityFinding(
                    finding_id="DECISION_NO_CONDITION_OR_INTERACTION",
                    dimension="decision",
                    level="REVIEW_HINT",
                    field_paths=("core_mechanic.trigger", "normal_rotation", "advanced_rotation"),
                    message=(
                        "触发条件里没有出现条件性表达，循环中也没有交互动作；"
                        "玩家可能只是在固定顺序里按键，而不需要根据战况改变动作或时机。"
                    ),
                )
            )

    for resource in getattr(concept, "resources", ()) or ():
        gained = set(getattr(resource, "gained_by_slots", ()) or ())
        spent = set(getattr(resource, "spent_by_slots", ()) or ())
        if gained and spent and spent <= gained:
            findings.append(
                ConceptQualityFinding(
                    finding_id="DECISION_RESOURCE_SAME_SLOT_CYCLE",
                    dimension="decision",
                    level="REVIEW_HINT",
                    field_paths=(f"resources[{getattr(resource, 'resource_id', '?')}]",),
                    message=(
                        "该资源的收入与支出发生在同一批槽位。这是结构事实："
                        "资源本身不要求玩家跨槽位调度。"
                        "但同一槽位内仍可能存在积累多少、何时消耗的取舍，"
                        "是否因此缺少决策需要人工判断。"
                    ),
                )
            )
    return findings


def _diagnose_mechanic(concept: Any) -> list[ConceptQualityFinding]:
    """Check payoff/limit shape without demanding a punitive mechanic.

    NOTE on the overlap threshold: 0.5 was chosen from a handful of hand-built
    examples (well-formed limits measured at most 0.14, genuine restatements at
    0.57 and above). It has never been checked against human labels, so the
    finding reports the measurement and lets a reviewer decide.
    """
    core = getattr(concept, "core_mechanic", None)
    payoff = _text(getattr(core, "payoff", ""))
    limitation = _text(getattr(core, "limitation", ""))
    findings: list[ConceptQualityFinding] = []

    overlap = _text_overlap(payoff, limitation)
    if overlap >= 0.5:
        findings.append(
            ConceptQualityFinding(
                finding_id="MECHANIC_LIMITATION_RESTATES_PAYOFF",
                dimension="mechanic",
                level="REVIEW_HINT",
                field_paths=("core_mechanic.payoff", "core_mechanic.limitation"),
                message=(
                    f"限制字段与收益字段的词面重叠率为 {overlap:.2f}，"
                    "限制可能只是把收益换个说法再写一次。"
                    "该阈值来自少量自建样本，未用人工标签校准；"
                    "两者共用同一机制词（例如同一个状态名）时也会推高重叠率，需要人工确认。"
                ),
            )
        )

    if _has_marker(limitation, FREQUENCY_LIMIT_MARKERS) and not _has_marker(
        limitation, FAILURE_MARKERS
    ):
        findings.append(
            ConceptQualityFinding(
                finding_id="MECHANIC_LIMIT_IS_FREQUENCY_ONLY",
                dimension="mechanic",
                level="REVIEW_HINT",
                field_paths=("core_mechanic.limitation",),
                message=(
                    "限制只表达了冷却、消耗或次数这类频率约束，没有描述不利条件或失败后果。"
                    "这不是缺陷：简单机制可以合理地没有惩罚性限制；"
                    "仅当设计意图包含风险时，才需要人工确认这部分是否缺失。"
                ),
            )
        )
    return findings


def _context_fields(character_context: Mapping[str, Any] | None) -> set[str]:
    if not isinstance(character_context, Mapping):
        return set()
    fields = {str(key) for key, value in character_context.items() if value not in (None, "", [], {})}
    return fields


def _diagnose_identity(
    concept: Any, character_context: Mapping[str, Any] | None
) -> list[ConceptQualityFinding]:
    """Check role/mechanic coherence; never infer identity from word counts."""
    findings: list[ConceptQualityFinding] = []
    identity = getattr(concept, "combat_identity", None)
    team_role = _text(getattr(identity, "team_role", ""))
    profession = _text(getattr(identity, "combat_profession", ""))
    normal, advanced = _rotation_view(concept)
    actions = set(normal) | set(advanced)
    core = getattr(concept, "core_mechanic", None)
    mechanic_text = " ".join(
        _text(getattr(core, name, "")) for name in ("rule", "trigger", "payoff", "limitation")
    )

    for resource in getattr(concept, "resources", ()) or ():
        actions |= set(getattr(resource, "gained_by_slots", ()) or ())
        actions |= set(getattr(resource, "spent_by_slots", ()) or ())

    fields = _context_fields(character_context)
    if not fields:
        findings.append(
            ConceptQualityFinding(
                finding_id="IDENTITY_CONTEXT_UNAVAILABLE",
                dimension="identity",
                level="NOT_ASSESSABLE",
                field_paths=("character_context",),
                message=(
                    "没有可用的角色资料，无法判断技能的核心动作与人物之间是否存在可解释联系。"
                    "此结论不代表辨识度不足。"
                ),
            )
        )
    else:
        usability_fields = {"personality", "weapon_design", "signature_weapon", "background", "story_hook"}
        if not fields & usability_fields:
            findings.append(
                ConceptQualityFinding(
                    finding_id="IDENTITY_CONTEXT_INSUFFICIENT",
                    dimension="identity",
                    level="NOT_ASSESSABLE",
                    field_paths=("character_context",),
                    message=(
                        "角色资料缺少性格、背景或武器等可用于连接机制维度的字段，"
                        "无法进行辨识度对照。"
                    ),
                )
            )

    wants_allies = team_role in ALLIED_ROLES or profession == "coordinator"
    if wants_allies and not actions & INTERACTION_ACTIONS and "队友" not in mechanic_text and "team" not in mechanic_text.lower():
        findings.append(
            ConceptQualityFinding(
                finding_id="IDENTITY_ROLE_WITHOUT_TEAM_INTERACTION",
                dimension="identity",
                level="REVIEW_HINT",
                field_paths=("combat_identity.team_role", "combat_identity.combat_profession"),
                message=(
                    f"队伍职责为 {team_role or '未声明'}、职业为 {profession or '未声明'}，"
                    "但两个循环与机制文本里都没有出现队友交互动作或协同描述。"
                    "这只是结构上的不一致，不是职责表达错误：辅助类职责也可以通过自身减伤、"
                    "仇恨承接或被动响应来体现，这些都不需要出现在循环里。是否真的不一致需要人工判断。"
                ),
            )
        )

    partners = getattr(getattr(concept, "team_synergy", None), "partner_ids", ()) or ()
    if partners and not actions & INTERACTION_ACTIONS:
        findings.append(
            ConceptQualityFinding(
                finding_id="SYNERGY_DECLARED_WITHOUT_INTERACTION_ACTION",
                dimension="identity",
                level="REVIEW_HINT",
                field_paths=("team_synergy.partner_ids", "normal_rotation", "advanced_rotation"),
                message=(
                    "协同字段声明了队友，但两个循环都只由自身槽位构成。"
                    "协同完全可能由被动或队友侧动作实现，因此这不构成缺陷；"
                    "此处仅记录“声明了协同但循环未体现”，供人工确认表达方式。"
                ),
            )
        )

    findings.append(
        ConceptQualityFinding(
            finding_id="IDENTITY_LINKAGE_NOT_ASSESSABLE",
            dimension="identity",
            level="NOT_ASSESSABLE",
            field_paths=("core_mechanic",),
            message=(
                "技能是否真正体现人物特质必须人工评审。本模块不使用角色名、职业词或道具词的出现次数作为依据，"
                "因为词频既不能证明也不能否定机制与人物之间的联系。"
            ),
        )
    )
    return findings


def diagnose_skill_concept(
    concept: Any,
    *,
    character_context: Mapping[str, Any] | None = None,
) -> ConceptQualityReport:
    """Return advisory findings for one Stage A concept.

    The concept is read through attribute access only, so both the V1 and the V2
    contract work without this module depending on either schema version. No
    model call, no I/O, no mutation: the same concept always yields the same
    findings in the same order.
    """
    findings: list[ConceptQualityFinding] = [
        *_diagnose_decision(concept),
        *_diagnose_mechanic(concept),
        *_diagnose_rotation(concept),
        *_diagnose_identity(concept, character_context),
    ]

    assessed = tuple(
        dimension
        for dimension in ALL_DIMENSIONS
        if any(finding.dimension == dimension and finding.level != "NOT_ASSESSABLE" for finding in findings)
    )
    review_only = tuple(
        dimension
        for dimension in ALL_DIMENSIONS
        if any(finding.dimension == dimension and finding.level == "NOT_ASSESSABLE" for finding in findings)
        and dimension not in assessed
    )
    return ConceptQualityReport(
        assessed_dimensions=assessed,
        review_only_dimensions=review_only,
        findings=tuple(findings),
        blocking=False,
    )

# --- manual calibration record format ----------------------------------------
#
# WHY this lives in the diagnostic module instead of a new tool: the project
# already ships human-review sheets under artifacts/
# (reference_dominance_human_calibration_v2/study_A_review_sheet_v3.zh-CN.csv).
# Reusing their shape - Chinese headers, one row per judged item - avoids a
# parallel review system. This is only a record format plus an honesty check; it
# performs no I/O and writes no files.

CALIBRATION_SCHEMA_VERSION = "concept_quality_calibration/1"

SampleSource = Literal["REAL_STAGE_A", "HUMAN_TRANSCRIBED", "SYNTHETIC"]
HumanVerdict = Literal["ACCEPT", "REJECT", "UNCERTAIN"]
CalibrationErrorType = Literal["NONE", "FALSE_POSITIVE", "FALSE_NEGATIVE"]

CALIBRATION_COLUMNS = (
    "样本ID",
    "样本来源",
    "finding",
    "诊断级别",
    "诊断理由",
    "人工判定",
    "误报类型",
    "人工解释",
)

CALIBRATION_INCOMPLETE = "CALIBRATION_INCOMPLETE"
CALIBRATION_READY = "CALIBRATION_READY"


@dataclass(frozen=True)
class CalibrationRow:
    """One reviewer decision about one finding of one sample.

    ``human_verdict`` stays ``None`` until a person fills it in. Keeping the
    unlabelled state explicit is what lets :func:`calibration_status` refuse to
    call unlabelled data a calibration result.
    """

    sample_id: str
    sample_source: SampleSource
    finding_id: str
    finding_level: str
    finding_reason: str
    human_verdict: HumanVerdict | None = None
    error_type: CalibrationErrorType | None = None
    human_note: str = ""

    def to_csv_row(self) -> tuple[str, ...]:
        return (
            self.sample_id,
            self.sample_source,
            self.finding_id,
            self.finding_level,
            self.finding_reason,
            self.human_verdict or "",
            self.error_type or "",
            self.human_note,
        )


def calibration_header() -> tuple[str, ...]:
    return CALIBRATION_COLUMNS


def calibration_rows(
    sample_id: str,
    report: "ConceptQualityReport",
    *,
    sample_source: SampleSource,
) -> list[CalibrationRow]:
    """Expand one diagnostic report into blank review rows, one per finding."""
    return [
        CalibrationRow(
            sample_id=sample_id,
            sample_source=sample_source,
            finding_id=finding.finding_id,
            finding_level=finding.level,
            finding_reason=finding.message,
        )
        for finding in report.findings
    ]


def format_calibration_csv(rows: Sequence[CalibrationRow]) -> str:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(CALIBRATION_COLUMNS)
    for row in rows:
        writer.writerow(row.to_csv_row())
    return buffer.getvalue()


def calibration_status(rows: Sequence[CalibrationRow]) -> str:
    """Say whether these rows can honestly be reported as a calibration result.

    Two conditions are required: every row carries a human verdict, and at least
    one row comes from a real Stage A generation. Hand-built samples and
    transcripts from design documents can exercise the rules, but they cannot
    stand in for a real generation distribution, so they never unlock
    ``CALIBRATION_READY`` on their own.
    """
    if not rows:
        return CALIBRATION_INCOMPLETE
    if any(row.human_verdict is None for row in rows):
        return CALIBRATION_INCOMPLETE
    if not any(row.sample_source == "REAL_STAGE_A" for row in rows):
        return CALIBRATION_INCOMPLETE
    return CALIBRATION_READY
