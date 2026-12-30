"""Thin V2 character realization over the shared model and B1C boundaries.

This module accepts B1B's frozen finalization input and a separately supplied
authoring-only guideline. It performs no planning, retrieval, action/tool
loop, Canon checking, or application routing.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from enum import Enum

from agents.character_generation_policy import (
    normalize_character_generation_mode,
)
from agents.errors import (
    ModelError,
    ModelMalformedResponseError,
    ModelOutputTruncatedError,
    ModelReasoningBudgetExhaustedError,
)
from agents.model_protocol import AgentModel
from agents.models import (
    AgentPrompt,
    ModelInvocationAudit,
    ModelTurn,
    NpcCharacterView,
    NpcRuntimeView,
)

from .character_draft import CharacterDraft
from .draft_output import (
    MAX_STRUCTURAL_RECOVERY_ATTEMPTS,
    CharacterDraftOutputAudit,
    CharacterDraftOutputFailureReason,
    CharacterDraftOutputStatus,
    CharacterDraftRecoveryInputV1,
    CharacterDraftStructureInspection,
    inspect_character_draft_output,
    merge_character_draft_recovery,
)
from .draft_proposal_v1 import (
    CHARACTER_DRAFT_PROPOSAL_V1,
    CHARACTER_DRAFT_PROPOSAL_V1_PROMPT_CONTRACT,
    CharacterDraftProposalError,
    CharacterDraftProposalV1,
)
from .finalization_input import CharacterFinalizationInputV1
from .intent import ExplicitGenderRequirement
from .naming_design import is_occupation_as_name

# Content-free shape of a rejected JSON payload, as produced by the adapter's
# parse diagnostic. Storing only these structural tokens tells a later reader
# whether the answer was truncated, fenced, or prose-wrapped, without keeping
# any model text.
_SAFE_PARSE_SHAPE = re.compile(
    r"err=[a-z0-9_]{1,48},line=\d{1,10},col=\d{1,10},len=\d{1,12},"
    r"fence=(?:yes|no),starts_brace=(?:yes|no),ends_brace=(?:yes|no)"
)

CHARACTER_GENERATION_V2_SYSTEM_CONTRACT = """Realize the frozen character-generation semantics in the provided B1B finalization input.

The input is the sole semantic authority. Do not reinterpret a raw request,
re-plan, search, retrieve, call tools, or add facts from outside its bounded
evidence and reference context. Preserve the resolved direction and required
generation fields exactly. When naming_design contains selected_name, copy
that exact player-facing display name to CharacterDraft.name. The selected
name is frozen Planner- or user-owned input; do not translate, transliterate,
expand, or substitute another name form or an occupation/title. Use that name
or natural pronouns in every character text field. When naming the character,
use only the selected name and any second name independently supported by the
user, Canon, or the frozen dual-identity direction; unselected or rejected
candidates are alternatives for review. A stylized name or codename can be
the only name the character goes by; leave any unsupported legal name unset.

An authoring-only guideline is appended separately from the B1B input. Apply
it as creative and review guidance, not as an in-world fact or source of field
authority. It does not change hard Canon, field authorization, or the frozen
generation semantics.

For field authorization, create new semantic content only when the field is
NEW_DESIGN_AUTHORIZED. For CANON_GROUNDED_ONLY fields, choose only an
authorized exact value; do not paraphrase or invent one. Do not create new
semantic content for UNAUTHORIZED fields.

Honor any explicit gender requirement in spec.hard_requirements exactly:
match its requested value, preserve an explicitly unspecified gender as null
or the existing unspecified value, and avoid any explicitly forbidden value.
When no explicit gender requirement is present, do not infer gender from a
name, appearance, clothing, or occupation; retain the existing creative freedom.

When requested_affiliation_id is present, set faction_id to that exact Canon
faction ID; do not substitute a different organization or invent an affiliation.

Character age, age band, lifespan, and birth time are not structured output
fields. Do not guess or add them merely to complete the profile. If the request
or supported Canon makes one of those details necessary, place it only in the
relevant narrative field. Set legal_age_status to minor, adult, or unknown;
use unknown when the request or Canon does not establish it. Never infer
adult status from appearance, height, rarity, behavior, or occupation. Unknown
does not mean adult, and known minor protections remain in force.

Record authorship in the existing new_design_elements array. For each
non-empty narrative field that contains newly authored content and is
NEW_DESIGN_AUTHORIZED, include the standalone declaration string
new_design:<field>: (for example, new_design:background:). Add no declaration
for empty fields or fields whose content is entirely an authorized exact
CANON_GROUNDED_ONLY value. Never declare UNAUTHORIZED fields. A declaration
classifies authorship; it does not grant field authorization or bypass Canon
consistency checks. Keep Canon-grounded claims tied to their real field-specific
B1B authority. Never invent Canon source IDs or generic canon_basis entries.

B1B evidence is field-specific, system-owned authority; it does not populate
generic canon_basis. Return canon_basis as an empty array. The system independently
validates exact CANON_GROUNDED_ONLY values from B1B. Do not copy that evidence
into generic basis entries or use it to support another field.

DIEGETIC PROSE BOUNDARY
A/S grades, rarity, stars, SSR/SR, banners, pulling, main/sub DPS, frontline or
backline slots, multipliers, constellations, relics, T0 and internal entity IDs
(`faction_008`, `division_022`, `business_unit_004`) are out-of-universe metadata.
Keep them only in structured `rarity`/`combat_role_profile`/`faction_id` fields.
Never write them as in-world ranks, faction codes, career history, titles or
events in any character text field. Use the official Chinese organization name
and diegetic tactical jobs instead. Never write "玩家会想要……" pitch openers,
"行为 A，却＋反差 B" pseudo-contrasts, or mechanical `XX·XX` weapon names.

Return only the root JSON object required by the shared CharacterDraft output
contract. Do not add an envelope, commentary, or markdown.

PLAYABLE VS NPC FRAMING
Unless the frozen input or request specifies npc_only, this is a playable
gacha-roster character: realize sharp visual silhouette, unmistakable off-duty
temperament and spoken voice in personality (never repeated work habits or
weapon/ability operation — personality facets should still read as human without
the badge or powers), a supported human tension, and a striking surreal-yet-bounded
weapon_design grounded in the frozen resolved_direction and visual_boundaries.
Describe background, personality, visual_direction, ability_concept and
weapon_design as positive Chinese in-world facts. Treat exclusions as silent
design boundaries. Never repeat them as negation or reviewer commentary such as
“不是街头收编”“不是基层协理员” or “避免看成XX制服”. Do not mix English
jargon such as “bureaucracy” into Chinese character prose. Give each weapon a
concise Chinese proper name suited to the character's aesthetic; do not assemble
a literal action-verb/container label such as “标记矛·预判匣” or an office-task
tool name such as “签收锤”, and do not literally weld hobby trinkets or
household hardware (e.g. doorknobs, notebooks, chalk) onto weapon geometry.

For playable primary damage dealers (main_dps when specified), keep triggers,
costs, targets and limits concrete while making the core combat effect work on a
generic battlefield through repeatable combat actions (never require pre-fight
errand walks or once-per-day per-location lockouts). Do not make it depend on a
pre-existing wall, building crack or cover. Translate occupational imagery into
a surreal manifestation that can appear wherever the battle takes place. Preserve
one strong visual memory anchor in visual_direction when it fits the frozen
direction and Canon. Keep `story_hook` as one continuous, self-consistent scene
rather than stitching a post-battle return onto a pre-mission dispatch dialogue.
用一次行动呈现偏置引发的反常结果与对手的应对，勿靠额外装备绕开触发条件。

CHARACTER FACETS AND BACKGROUND
Consistency means the authored facts can coexist, not that every facet shares one
root cause. Personality, earlier life, occupation, private interests, visual taste,
weapon and ability may have distinct origins, natural contrasts, and nonfunctional
aspects. Do not repeat one temperament label across fields or turn each interest
into combat. Keep background concise around defining choices, present standing,
or unresolved tension; ordinary moments and selective blank space are valid when
authorized, and do not force a pre-enlistment civilian-trade resume, trauma,
betrayal, or a fixed turning-point formula.
Keep the fields' information roles distinct and avoid hollow slogans."""


CHARACTER_DRAFT_RECOVERY_SYSTEM_CONTRACT = """Complete one structural recovery for the provided B1C recovery input.

Return ONLY the explicitly requested fields listed in missing_fields. Do not
rewrite any field in original_partial_draft and do not add extra fields. Use
only the same frozen finalization authority: CANON_GROUNDED_ONLY fields must
use an authorized exact value, and UNAUTHORIZED fields must not be invented.
If canon_basis is among missing_fields, return it as an empty array. Do not
copy field-specific B1B evidence into generic basis entries. When naming the character in a recovered field, use naming_design.selected_name.
Any second name needs independent support from the user, Canon, or the frozen
dual-identity direction. Unselected or rejected candidates are for review.
Honor any explicit gender requirement in spec.hard_requirements for gender
fields being recovered; do not infer gender when no such requirement exists.
Do not reinterpret a raw request, re-plan, search, retrieve, or call tools.
Preserve the diegetic prose boundary: never repeat game grades, rarity, pull
terms, combat slots or balance jargon in recovered character text fields.

Return only a root JSON object containing the requested missing fields."""


CHARACTER_GENERATION_V2_PROPOSAL_SYSTEM_CONTRACT = """Create an editable character proposal from the frozen B1B input.

The frozen input is the only semantic authority. Do not reinterpret the raw
request, re-plan, search, retrieve, call tools, add outside facts, or exceed
field_authorization_policy. Preserve explicit user constraints. Use only
authorized exact values for CANON_GROUNDED_ONLY fields and do not create
content for UNAUTHORIZED fields.

Respect naming_design.selected_name exactly when it is present. Use it or
natural pronouns to refer to the character in background, story_hook,
social_role and all other character prose. A stylized name or codename can
stand as the sole name; leave any unsupported legal name unset. Preserve any
explicit gender requirement exactly; do not infer gender from a name,
appearance, clothing, or occupation. requested_affiliation_id and the
combat-role structure are program-owned from the frozen input and must not be
invented or returned as generated identifiers.

Do not output exact age, age range, age band, lifespan, or birth time. Use
legal_age_status only as minor, adult, or unknown; use unknown unless the
request or supported Canon establishes a different value. Unknown never means
adult, and known minor protections remain in force.

Never fabricate ungrounded Canon facts, secret lore, or UNAUTHORIZED fields.
However, for any playable character (non-npc_only) where NEW_DESIGN_AUTHORIZED
permits authorship, do NOT leave ability_concept, social_role, knowledge_scope,
visual_direction, or weapon_design as null: author concrete, bounded creative
proposals (especially a finite, non-omnipotent ability_concept with clear
trigger/limit and a surreal conceptual weapon_design rather than literal
workwear/utility props). Relationship ideas are prose proposals, not formal
relationships or references. Visual direction is an unvalidated proposal. The
program will create IDs, structure, default collections, and review diagnostics.

DIEGETIC PROSE BOUNDARY
A/S grades, rarity, stars, SSR/SR, banners, pulling, main/sub DPS, frontline or
backline slots, multipliers, constellations, relics, T0 and internal entity IDs
(`faction_008`, `division_022`, `business_unit_004`) are out-of-universe metadata.
Keep them only in structured `rarity`/`combat_role_profile`/`faction_id` fields.
Never write them as in-world ranks, faction codes, career history, titles or
events in any proposal text field. Use the official Chinese organization name
and diegetic tactical jobs instead. Never write "玩家会想要……" pitch openers,
"行为 A，却＋反差 B" pseudo-contrasts, or mechanical `XX·XX` weapon names.

Return only the versioned JSON root object described by the Proposal contract.
Close every JSON array (`personality`, `relationship_ideas`) with `]` before opening the next root key, and keep `weapon_design` strictly to its 8 content keys.
Do not add markdown or surrounding prose.

PLAYABLE PROPOSAL REALIZATION
When authorized, output personality as a JSON array of 4–6 independent short sentences, one
distinct habit, attitude or choice per string. Never merge them into one paragraph
or a one-item list. Do not rely on string_to_array normalization.
When not marked npc_only, preserve the resolved_direction's voice, visual design
and conceptual weapon in concrete prose, guided by the target organization's
social level, Canon duties, generation_note and avoid_default_roles. There is no
universal dress code or required anti-institutional attitude: redesigned uniforms,
formalwear, tailored coats, functional fashion and streetwear can all fit when
they match the supplied ecology. Preserve the selected upbringing. A neighborhood
or grassroots origin is one option, never the default or fallback. Everyday
scenes do not establish origin. 在冻结事实之内，先写角色登场的轮廓、她自己挑选的材质和媒介展开的奇观。
蹲箱划线的技工、在作训服留旧号码布或围裙护片的退役选手与掌勺学徒、靠小旗哨子贴纸的宣讲员，即使冠以特招或顾问头衔，也不足以撑起立绘。
用实际剪裁与异象变化体现其个人审美，保留明确指定的身份与限制。 Make `personality` legible beyond work procedures; humor, pride,
reserve, restraint, mischief, tastes and social choices can stand independently
of missions and superpowers. Calm or professional traits remain valid when
individualized. Keep facets fact-compatible, not single-note; an interest need not become a combat mechanic,
and weapon names need not translate a personality label or graft hobby hardware literally onto weapon shapes (never slap doorknobs or notebooks onto a weapon). Keep background concise around a defining stance, turning point, or present tension rather than forcing a pre-enlistment civilian-trade resume; selective blank space is fine. Keep ordinary joys; never default to trauma. Where Canon regulates attire or equipment,
ground customization in its stated route without inventing approval.
In `relationship_ideas`, show whose interests clash and what changed; new people and old
acquaintances are proposals for review, never established relationships, and no
fixed relationship count is required. When requested_affiliation_id or
requested_sub_unit is present in the frozen input, anchor occupation, social_role,
and background strictly in that organization's exact official Chinese name, Canon
duties, and verbatim place names — NEVER fabricate nonexistent parent agencies
(such as "治安裁决体系") or misspell Canon districts.
Do not flatten visual_direction to a conservative standard uniform when the
resolved direction and supplied organization ecology support a distinctive
silhouette or one strong visual memory anchor.
Write every generated character-facing prose field in Chinese as positive
in-world facts, preserving explicit frozen proper names exactly. Keep exclusions
silent; never repeat them as character negations or reviewer notes. Do not mix
English jargon such as "bureaucracy" into the prose. Give each weapon a
concise Chinese proper name suited to its aesthetic, not a literal action and
container construction such as "标记矛·预判匣" or an office-task tool name such
as "签收锤". Keep `story_hook` as one coherent scene without stitching
incompatible pre-sortie and post-battle moments together.

For a playable primary damage dealer (main_dps when specified), keep triggers,
costs, targets and limits concrete while making the central combat effect work
in a generic battlefield through repeatable combat actions (no pre-fight walk
chores or once-per-day location lockouts). Do not require a pre-existing wall,
building crack or cover. Translate occupational imagery into a surreal
manifestation that can appear wherever battle takes place. Keep one strong
visual memory anchor in visual_direction when it fits the frozen direction and
Canon.
在冻结方向内，用一次具体行动写出触发后旁观者能看见的反常结果与对手的应对，保留偏置作为“个人概念法则”的独特仪式感与戏剧规则感。
能力、装备和限制须相互一致，不靠临时添加的装置绕开代价。写活人物在单位公文与考核之外的都市风味、审美趣味与私人选择。"""


class CharacterGenerationV2Status(str, Enum):
    """Finite outcomes from one V2 generation orchestration."""

    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class CharacterGenerationV2FailureReason(str, Enum):
    """Content-free failures that callers may handle without parsing errors."""

    PROVIDER_FAILURE = "PROVIDER_FAILURE"
    STRUCTURED_OUTPUT_FAILURE = "STRUCTURED_OUTPUT_FAILURE"
    DRAFT_STRUCTURE_FAILURE = "DRAFT_STRUCTURE_FAILURE"
    STRUCTURAL_RECOVERY_FAILURE = "STRUCTURAL_RECOVERY_FAILURE"
    RECOVERY_PROVIDER_FAILURE = "RECOVERY_PROVIDER_FAILURE"
    FIELD_AUTHORIZATION_VIOLATION = "FIELD_AUTHORIZATION_VIOLATION"
    NAMING_VALIDATION_FAILURE = "NAMING_VALIDATION_FAILURE"
    HARD_REQUIREMENT_VIOLATION = "HARD_REQUIREMENT_VIOLATION"
    PROPOSAL_CONTRACT_FAILURE = "PROPOSAL_CONTRACT_FAILURE"
    OUTPUT_TOKEN_BUDGET_EXCEEDED = "OUTPUT_TOKEN_BUDGET_EXCEEDED"
    REASONING_BUDGET_EXHAUSTED = "REASONING_BUDGET_EXHAUSTED"


@dataclass(frozen=True)
class CharacterGenerationV2Audit:
    """Bounded lineage, logical-call accounting, and sanitized runtime audits."""

    request_id: str
    spec_id: str
    spec_digest: str
    initial_call_count: int
    recovery_call_count: int
    model_invocations: tuple[ModelInvocationAudit, ...] = ()
    draft_output_audit: CharacterDraftOutputAudit | None = None
    draft_output_inspection: CharacterDraftStructureInspection | None = None
    naming_enforcement: str = "NOT_APPLICABLE"
    proposal_failure_code: str | None = None
    proposal_failure_path: str | None = None
    # Content-free shape of a rejected proposal payload (error kind, offset,
    # length, fence and brace presence). It never carries model text, and it is
    # what distinguishes "truncated" from "wrapped in prose" on a later failure.
    proposal_parse_shape: str | None = None
    proposal_version: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "model_invocations", tuple(self.model_invocations))
        if self.initial_call_count not in (0, 1):
            raise ValueError("V2 permits at most one initial logical model call")
        if not 0 <= self.recovery_call_count <= MAX_STRUCTURAL_RECOVERY_ATTEMPTS:
            raise ValueError("V2 recovery calls exceed the shared B1C recovery limit")
        if self.recovery_call_count and self.initial_call_count != 1:
            raise ValueError("a recovery call requires one initial logical call")
        if self.logical_call_count > 2 or len(self.model_invocations) > 2:
            raise ValueError("V2 generation audit exceeds its two-call bound")
        if (self.proposal_failure_code is None) != (self.proposal_failure_path is None):
            raise ValueError("proposal failure code and field path must be recorded together")

    @property
    def logical_call_count(self) -> int:
        """Count semantic invocations, not provider transport attempts."""

        return self.initial_call_count + self.recovery_call_count

    @property
    def recovery_used(self) -> bool:
        """Report whether the single structural recovery invocation ran."""

        return self.recovery_call_count == 1


@dataclass(frozen=True)
class CharacterGenerationV2Result:
    """One formal draft, one review-first proposal, or a finite failure."""

    status: CharacterGenerationV2Status
    audit: CharacterGenerationV2Audit
    draft: CharacterDraft | None = None
    proposal: CharacterDraftProposalV1 | None = None
    failure_reason: CharacterGenerationV2FailureReason | None = None

    def __post_init__(self) -> None:
        if self.status is CharacterGenerationV2Status.COMPLETED:
            has_draft = isinstance(self.draft, CharacterDraft)
            has_proposal = isinstance(self.proposal, CharacterDraftProposalV1)
            if has_draft == has_proposal or self.failure_reason is not None:
                raise ValueError("COMPLETED result requires exactly one draft or proposal")
        elif self.status is CharacterGenerationV2Status.FAILED:
            if self.draft is not None or self.proposal is not None or self.failure_reason is None:
                raise ValueError("FAILED result requires a finite reason and no output")
        else:
            raise ValueError("unsupported V2 generation result status")


class CharacterGenerationV2Generator:
    """Generate either a legacy offline fixture draft or a Live review proposal."""

    def __init__(
        self,
        model: AgentModel,
        *,
        authoring_guideline: Mapping[str, object],
        proposal_mode: bool = False,
        ability_canon: Sequence[str] = (),
        reasoning_mode: str = "balanced",
        output_token_budget: int | None = None,
        request_timeout_seconds: float | None = None,
        request_timeout_provider: Callable[[], float | None] | None = None,
    ) -> None:
        if not isinstance(proposal_mode, bool):
            raise TypeError("proposal_mode must be a boolean")
        if not isinstance(authoring_guideline, Mapping):
            raise TypeError("authoring_guideline must be a mapping")
        if authoring_guideline.get("id") != "AUTHORING-GUIDELINE-001":
            raise ValueError("authoring_guideline must identify AUTHORING-GUIDELINE-001")
        if authoring_guideline.get("classification") != "AUTHORING_GUIDELINE":
            raise ValueError("authoring_guideline must remain authoring-only guidance")
        guideline_text = authoring_guideline.get("text")
        if not isinstance(guideline_text, str) or not guideline_text.strip():
            raise ValueError("authoring_guideline text must be non-empty")

        self._model = model
        self._authoring_guideline = guideline_text.strip()
        self._proposal_mode = proposal_mode
        self._reasoning_mode = normalize_character_generation_mode(reasoning_mode)
        self._output_token_budget = output_token_budget
        # Canon paragraphs that define individual bias, kept ahead of the
        # authoring guideline so the generator writes a real ability instead of
        # a weapon caption.
        self._ability_canon = _render_ability_canon_block(ability_canon)
        if request_timeout_seconds is not None and (
            isinstance(request_timeout_seconds, bool)
            or not isinstance(request_timeout_seconds, (int, float))
            or not 1 <= request_timeout_seconds <= 300
        ):
            raise ValueError(
                "request_timeout_seconds must be from 1 to 300 seconds"
            )
        self._request_timeout_seconds = (
            float(request_timeout_seconds)
            if request_timeout_seconds is not None
            else None
        )
        self._request_timeout_provider = request_timeout_provider

    def _prompt_request_timeout(self) -> float | None:
        if self._request_timeout_provider is not None:
            requested = self._request_timeout_provider()
            if requested is not None and (
                isinstance(requested, bool)
                or not isinstance(requested, (int, float))
                or not 1 <= requested <= 300
            ):
                raise ValueError(
                    "request_timeout_seconds must be from 1 to 300 seconds"
                )
            return float(requested) if requested is not None else None
        return self._request_timeout_seconds

    def generate(self, finalization_input: CharacterFinalizationInputV1) -> CharacterGenerationV2Result:
        """Generate one Live proposal or a strict draft with bounded recovery."""

        if not isinstance(finalization_input, CharacterFinalizationInputV1):
            raise TypeError("finalization_input must be CharacterFinalizationInputV1")

        if self._proposal_mode:
            return self._generate_proposal(finalization_input)

        model_invocations: list[ModelInvocationAudit] = []
        initial_call_count = 1
        request_timeout_seconds = self._prompt_request_timeout()
        try:
            turn = self._model.generate(
                _generation_prompt(
                    finalization_input,
                    authoring_guideline=self._authoring_guideline,
                    ability_canon=self._ability_canon,
                    reasoning_mode=self._reasoning_mode,
                    max_output_tokens=self._output_token_budget,
                    request_timeout_seconds=request_timeout_seconds,
                )
            )
        except ModelOutputTruncatedError as error:
            _append_error_audit(model_invocations, error)
            return _failed(
                finalization_input,
                (
                    CharacterGenerationV2FailureReason.REASONING_BUDGET_EXHAUSTED
                    if isinstance(error, ModelReasoningBudgetExhaustedError)
                    else CharacterGenerationV2FailureReason.OUTPUT_TOKEN_BUDGET_EXCEEDED
                ),
                initial_call_count=initial_call_count,
                recovery_call_count=0,
                model_invocations=model_invocations,
            )
        except ModelMalformedResponseError as error:
            _append_error_audit(model_invocations, error)
            return _failed(
                finalization_input,
                CharacterGenerationV2FailureReason.STRUCTURED_OUTPUT_FAILURE,
                initial_call_count=initial_call_count,
                recovery_call_count=0,
                model_invocations=model_invocations,
            )
        except ModelError as error:
            _append_error_audit(model_invocations, error)
            return _failed(
                finalization_input,
                CharacterGenerationV2FailureReason.PROVIDER_FAILURE,
                initial_call_count=initial_call_count,
                recovery_call_count=0,
                model_invocations=model_invocations,
            )

        _append_turn_audit(model_invocations, turn)
        if not _has_structured_mapping(turn):
            return _failed(
                finalization_input,
                CharacterGenerationV2FailureReason.STRUCTURED_OUTPUT_FAILURE,
                initial_call_count=initial_call_count,
                recovery_call_count=0,
                model_invocations=model_invocations,
            )

        initial_output = inspect_character_draft_output(
            turn.structured_output,
            finalization_input,
        )
        if initial_output.status is CharacterDraftOutputStatus.READY:
            return _completed(
                finalization_input,
                initial_output.draft,
                initial_call_count=initial_call_count,
                recovery_call_count=0,
                model_invocations=model_invocations,
                output_audit=initial_output.audit,
                output_inspection=initial_output.inspection,
            )
        if initial_output.status is CharacterDraftOutputStatus.FAILED:
            return _failed(
                finalization_input,
                _output_failure_reason(
                    initial_output.failure_reason,
                    fallback=CharacterGenerationV2FailureReason.DRAFT_STRUCTURE_FAILURE,
                ),
                initial_call_count=initial_call_count,
                recovery_call_count=0,
                model_invocations=model_invocations,
                output_audit=initial_output.audit,
                output_inspection=initial_output.inspection,
            )

        recovery_input = initial_output.recovery_input
        if not isinstance(recovery_input, CharacterDraftRecoveryInputV1):
            return _failed(
                finalization_input,
                CharacterGenerationV2FailureReason.DRAFT_STRUCTURE_FAILURE,
                initial_call_count=initial_call_count,
                recovery_call_count=0,
                model_invocations=model_invocations,
                output_audit=initial_output.audit,
                output_inspection=initial_output.inspection,
            )

        # INVARIANT: this direct second invocation is reachable only from the
        # one B1C RECOVERY_REQUIRED result; no loop or semantic retry exists.
        recovery_call_count = 1
        try:
            recovery_turn = self._model.generate(
                _recovery_prompt(
                    recovery_input,
                    authoring_guideline=self._authoring_guideline,
                    ability_canon=self._ability_canon,
                    reasoning_mode=self._reasoning_mode,
                    max_output_tokens=self._output_token_budget,
                    request_timeout_seconds=self._prompt_request_timeout(),
                )
            )
        except ModelOutputTruncatedError as error:
            _append_error_audit(model_invocations, error)
            return _failed(
                finalization_input,
                (
                    CharacterGenerationV2FailureReason.REASONING_BUDGET_EXHAUSTED
                    if isinstance(error, ModelReasoningBudgetExhaustedError)
                    else CharacterGenerationV2FailureReason.OUTPUT_TOKEN_BUDGET_EXCEEDED
                ),
                initial_call_count=initial_call_count,
                recovery_call_count=recovery_call_count,
                model_invocations=model_invocations,
                output_audit=initial_output.audit,
                output_inspection=initial_output.inspection,
            )
        except ModelError as error:
            _append_error_audit(model_invocations, error)
            return _failed(
                finalization_input,
                CharacterGenerationV2FailureReason.RECOVERY_PROVIDER_FAILURE,
                initial_call_count=initial_call_count,
                recovery_call_count=recovery_call_count,
                model_invocations=model_invocations,
                output_audit=initial_output.audit,
                output_inspection=initial_output.inspection,
            )

        _append_turn_audit(model_invocations, recovery_turn)
        if not _has_structured_mapping(recovery_turn):
            return _failed(
                finalization_input,
                CharacterGenerationV2FailureReason.STRUCTURAL_RECOVERY_FAILURE,
                initial_call_count=initial_call_count,
                recovery_call_count=recovery_call_count,
                model_invocations=model_invocations,
                output_audit=initial_output.audit,
                output_inspection=initial_output.inspection,
            )

        recovered = merge_character_draft_recovery(
            recovery_input,
            recovery_turn.structured_output,
        )
        if recovered.status is CharacterDraftOutputStatus.READY:
            return _completed(
                finalization_input,
                recovered.draft,
                initial_call_count=initial_call_count,
                recovery_call_count=recovery_call_count,
                model_invocations=model_invocations,
                output_audit=recovered.audit,
                output_inspection=recovered.inspection,
            )
        return _failed(
            finalization_input,
            _output_failure_reason(
                recovered.failure_reason,
                fallback=CharacterGenerationV2FailureReason.STRUCTURAL_RECOVERY_FAILURE,
            ),
            initial_call_count=initial_call_count,
            recovery_call_count=recovery_call_count,
            model_invocations=model_invocations,
            output_audit=recovered.audit,
            output_inspection=recovered.inspection,
        )

    def _generate_proposal(
        self,
        finalization_input: CharacterFinalizationInputV1,
    ) -> CharacterGenerationV2Result:
        """Make one Live call; missing optional proposal content never retries."""

        model_invocations: list[ModelInvocationAudit] = []
        try:
            turn = self._model.generate(
                _proposal_prompt(
                    finalization_input,
                    authoring_guideline=self._authoring_guideline,
                    ability_canon=self._ability_canon,
                    reasoning_mode=self._reasoning_mode,
                    max_output_tokens=self._output_token_budget,
                    request_timeout_seconds=self._prompt_request_timeout(),
                )
            )
        except ModelOutputTruncatedError as error:
            _append_error_audit(model_invocations, error)
            return _failed(
                finalization_input,
                (
                    CharacterGenerationV2FailureReason.REASONING_BUDGET_EXHAUSTED
                    if isinstance(error, ModelReasoningBudgetExhaustedError)
                    else CharacterGenerationV2FailureReason.OUTPUT_TOKEN_BUDGET_EXCEEDED
                ),
                initial_call_count=1,
                recovery_call_count=0,
                model_invocations=model_invocations,
                proposal_version=CHARACTER_DRAFT_PROPOSAL_V1,
            )
        except ModelMalformedResponseError as error:
            _append_error_audit(model_invocations, error)
            diagnostics = getattr(error, "finalization_diagnostics", None)
            contract_reason = (
                diagnostics.get("contract_reason")
                if isinstance(diagnostics, Mapping)
                else None
            )
            safe_contract_reasons = {
                "FINALIZATION_EMPTY",
                "FINALIZATION_INVALID_JSON",
                "FINALIZATION_WRONG_TOP_LEVEL",
            }
            shape = getattr(error, "parse_diagnostic", None)
            return _failed(
                finalization_input,
                CharacterGenerationV2FailureReason.STRUCTURED_OUTPUT_FAILURE,
                initial_call_count=1,
                recovery_call_count=0,
                model_invocations=model_invocations,
                proposal_parse_shape=(
                    shape
                    if isinstance(shape, str) and _SAFE_PARSE_SHAPE.fullmatch(shape)
                    else None
                ),
                proposal_failure_code=(
                    contract_reason
                    if isinstance(contract_reason, str)
                    and contract_reason in safe_contract_reasons
                    else None
                ),
                proposal_failure_path=(
                    "$"
                    if isinstance(contract_reason, str)
                    and contract_reason in safe_contract_reasons
                    else None
                ),
                proposal_version=CHARACTER_DRAFT_PROPOSAL_V1,
            )
        except ModelError as error:
            _append_error_audit(model_invocations, error)
            return _failed(
                finalization_input,
                CharacterGenerationV2FailureReason.PROVIDER_FAILURE,
                initial_call_count=1,
                recovery_call_count=0,
                model_invocations=model_invocations,
                proposal_version=CHARACTER_DRAFT_PROPOSAL_V1,
            )

        _append_turn_audit(model_invocations, turn)
        if not _has_structured_mapping(turn):
            return _failed(
                finalization_input,
                CharacterGenerationV2FailureReason.STRUCTURED_OUTPUT_FAILURE,
                initial_call_count=1,
                recovery_call_count=0,
                model_invocations=model_invocations,
                proposal_version=CHARACTER_DRAFT_PROPOSAL_V1,
            )
        try:
            proposal = CharacterDraftProposalV1.from_provider_mapping(
                turn.structured_output,
                finalization_input,
            )
        except CharacterDraftProposalError as error:
            return _failed(
                finalization_input,
                CharacterGenerationV2FailureReason.PROPOSAL_CONTRACT_FAILURE,
                initial_call_count=1,
                recovery_call_count=0,
                model_invocations=model_invocations,
                proposal_failure_code=error.reason_code,
                proposal_failure_path=error.field_path,
                proposal_version=CHARACTER_DRAFT_PROPOSAL_V1,
            )

        return CharacterGenerationV2Result(
            status=CharacterGenerationV2Status.COMPLETED,
            audit=_audit(
                finalization_input,
                initial_call_count=1,
                recovery_call_count=0,
                model_invocations=model_invocations,
                output_audit=None,
                output_inspection=None,
                naming_enforcement_status="FROZEN_PROPOSAL_NAME",
                proposal_version=CHARACTER_DRAFT_PROPOSAL_V1,
            ),
            proposal=proposal,
        )


def _proposal_prompt(
    finalization_input: CharacterFinalizationInputV1,
    *,
    authoring_guideline: str,
    ability_canon: str = "",
    reasoning_mode: str = "balanced",
    max_output_tokens: int | None = None,
    request_timeout_seconds: float | None = None,
) -> AgentPrompt:
    """Request the one-call versioned proposal used by Live generation."""

    return _prompt(
        finalization_input,
        authoring_guideline=authoring_guideline,
        ability_canon=ability_canon,
        shared_system_prefix=(
            CHARACTER_GENERATION_V2_PROPOSAL_SYSTEM_CONTRACT
            + "\n\n"
            + CHARACTER_DRAFT_PROPOSAL_V1_PROMPT_CONTRACT
        ),
        payload=finalization_input.to_model_input(),
        response_format=CHARACTER_DRAFT_PROPOSAL_V1,
        invocation_purpose="generation",
        turn_number=1,
        reasoning_mode=reasoning_mode,
        max_output_tokens=max_output_tokens,
        request_timeout_seconds=request_timeout_seconds,
    )


def _generation_prompt(
    finalization_input: CharacterFinalizationInputV1,
    *,
    authoring_guideline: str,
    ability_canon: str = "",
    reasoning_mode: str = "balanced",
    max_output_tokens: int | None = None,
    request_timeout_seconds: float | None = None,
) -> AgentPrompt:
    """Build the B1B prompt with the separate authoring-only guideline."""

    return _prompt(
        finalization_input,
        authoring_guideline=authoring_guideline,
        ability_canon=ability_canon,
        shared_system_prefix=CHARACTER_GENERATION_V2_SYSTEM_CONTRACT,
        payload=finalization_input.to_model_input(),
        response_format="character_draft",
        invocation_purpose="generation",
        turn_number=1,
        reasoning_mode=reasoning_mode,
        max_output_tokens=max_output_tokens,
        request_timeout_seconds=request_timeout_seconds,
    )


def _recovery_prompt(
    recovery_input: CharacterDraftRecoveryInputV1,
    *,
    authoring_guideline: str,
    ability_canon: str = "",
    reasoning_mode: str = "balanced",
    max_output_tokens: int | None = None,
    request_timeout_seconds: float | None = None,
) -> AgentPrompt:
    """Use B1C recovery input and the same non-factual authoring guidance."""

    return _prompt(
        recovery_input.finalization_input,
        authoring_guideline=authoring_guideline,
        ability_canon=ability_canon,
        shared_system_prefix=CHARACTER_DRAFT_RECOVERY_SYSTEM_CONTRACT,
        payload=recovery_input.to_model_input(),
        response_format="character_draft_recovery",
        invocation_purpose="structural_recovery",
        turn_number=2,
        reasoning_mode=reasoning_mode,
        max_output_tokens=max_output_tokens,
        request_timeout_seconds=request_timeout_seconds,
    )


def _render_ability_canon_block(ability_canon: Sequence[str]) -> str:
    """Render the World Bible bias definition as one prompt section.

    Returns an empty string when nothing was projected, so offline fixtures that
    never wire the Canon resource keep their previous prompt exactly.
    """

    items = [
        item.strip()
        for item in ability_canon
        if isinstance(item, str) and item.strip()
    ]
    if not items:
        return ""
    return (
        "WORLD_ABILITY_CANON (HARD_CANON, quoted from the project World Bible):\n"
        + "\n".join(f"- {item}" for item in items)
        + "\n\nA playable character's ability_concept must follow these rules: an "
        "individual bias is one describable personal rule that shifts reality in a "
        "small, self-consistent way. State what reality does differently, when it "
        "triggers, and where it stops. It is not element magic, not raw damage, and "
        "not the character's job performed better. Perception, line of sight, shadow, "
        "rhythm, a spoken promise, position, time offset or being noticed are valid "
        "carriers; physical handiwork is only one option and must not be the default.\n"
    )


def _with_authoring_guideline(system_contract: str, guideline: str) -> str:
    """Attach the guidance after a contract; kept for callers that order it that way.

    The live prompts no longer use this ordering: `_compose_system_contract`
    keeps the JSON contract last. The banner text lives in
    `_authoring_guidance_block` so the two orderings cannot drift apart.
    """

    return system_contract + "\n\n" + _authoring_guidance_block(guideline)


def _authoring_guidance_block(guideline: str) -> str:
    """Render the authoring-only guidance as one trailing-before-contract block."""

    return (
        "AUTHORING_GUIDELINE-001 (authoring method, not an in-world fact):\n\n"
        + guideline
        + "\n\nPLAYABLE BANNER REALIZATION FRAMING (authoring discipline):\n"
        "For playable characters (non-npc_only), AUTHORING-GUIDELINE-001's "
        "restraint rules forbid fabricating omnipotent power-creep, numeric stats, "
        "or unauthorized Canon. They do not impose a job tier, street-level persona, "
        "anti-institutional attitude, or dress code. Realize the resolved_direction "
        "with a distinctive visual_design, human personality, and bounded conceptual "
        "weapon_design consistent with the target organization's duties and "
        "generation guidance in supplied Canon; apply minor/"
        "younger-presenting safeguards strictly when the character is minor or "
        "explicitly youthful rather than using unknown age as a reason to sanitize "
        "every unspecified playable design. All authored character prose should use "
        "Chinese positive in-world facts, without English jargon or negative rule "
        "echoes; preserve explicit frozen proper names. A playable primary damage "
        "dealer's bounded ability should work on a generic battlefield without "
        "requiring existing walls, cracks, or cover, and visual_direction should "
        "keep a strong memory anchor when compatible with the frozen direction."
    )


def _compose_system_contract(
    *,
    ability_canon: str,
    authoring_guideline: str,
    json_contract: str,
) -> str:
    """Order one system message so the JSON contract closes it.

    INVARIANT: the JSON output contract is the LAST thing the model reads.
    Craft guidance is long prose, and when it trails the contract the model
    tends to answer in prose; a proposal call has no structural recovery, so
    one drifted answer loses the whole generation. This is an ordering fix, not
    an extra instruction: no wording is added and every block is still sent
    exactly once.
    """

    return "\n\n".join(
        block
        for block in (ability_canon, _authoring_guidance_block(authoring_guideline), json_contract)
        if block
    )


def _prompt(
    finalization_input: CharacterFinalizationInputV1,
    *,
    authoring_guideline: str,
    payload: Mapping[str, object],
    response_format: str,
    invocation_purpose: str,
    turn_number: int,
    shared_system_prefix: str,
    ability_canon: str = "",
    reasoning_mode: str = "balanced",
    max_output_tokens: int | None = None,
    request_timeout_seconds: float | None = None,
) -> AgentPrompt:
    # AgentPrompt requires NPC views for compatibility. LiveLLMAdapter sends
    # only authoring_payload on this path, so these fixed sentinels are never
    # provider-visible and cannot smuggle runtime or identity context.
    # Use the same complete static text for audit and transport. The adapter
    # removes only an exact leading copy when constructing user.task_contract.
    normalized_mode = normalize_character_generation_mode(reasoning_mode)
    contract = _compose_system_contract(
        ability_canon=ability_canon,
        authoring_guideline=authoring_guideline,
        json_contract=shared_system_prefix,
    )
    return AgentPrompt(
        system_contract=contract,
        character=NpcCharacterView(
            "v2-no-character", "", "", (), (), "", "", (), "", ""
        ),
        runtime=NpcRuntimeView("v2-no-runtime", "", None, (), ()),
        messages=(),
        available_tools=(),
        session_id=finalization_input.request_id,
        turn_number=turn_number,
        response_format=response_format,
        authoring_payload=payload,
        invocation_purpose=invocation_purpose,
        request_timeout_seconds=(
            request_timeout_seconds
            if request_timeout_seconds is not None
            else 180.0
        ),
        shared_system_prefix=contract,
        reasoning_mode=normalized_mode,
        timeout_retry_policy="character_generation_v2",
        max_output_tokens=max_output_tokens,
    )


def _has_structured_mapping(turn: object) -> bool:
    """Reject tools, text-only turns, and unexpected model return values."""

    return (
        isinstance(turn, ModelTurn)
        and not turn.tool_calls
        and isinstance(turn.structured_output, Mapping)
    )


def _output_failure_reason(
    reason: CharacterDraftOutputFailureReason | None,
    *,
    fallback: CharacterGenerationV2FailureReason,
) -> CharacterGenerationV2FailureReason:
    """Expose B1A value violations separately from structural draft failures."""

    if reason in {
        CharacterDraftOutputFailureReason.FIELD_AUTHORIZATION_VIOLATION,
        CharacterDraftOutputFailureReason.CANON_VALUE_MISMATCH,
        CharacterDraftOutputFailureReason.RECOVERY_UNAUTHORIZED_FIELD,
        CharacterDraftOutputFailureReason.RECOVERY_INVALID_CANON_VALUE,
    }:
        return CharacterGenerationV2FailureReason.FIELD_AUTHORIZATION_VIOLATION
    return fallback


def _append_turn_audit(
    audits: list[ModelInvocationAudit], turn: object
) -> None:
    if isinstance(turn, ModelTurn) and isinstance(turn.invocation, ModelInvocationAudit):
        audits.append(turn.invocation)


def _append_error_audit(
    audits: list[ModelInvocationAudit], error: ModelError
) -> None:
    if isinstance(error.audit, ModelInvocationAudit):
        audits.append(error.audit)


def _completed(
    finalization_input: CharacterFinalizationInputV1,
    draft: CharacterDraft | None,
    *,
    initial_call_count: int,
    recovery_call_count: int,
    model_invocations: list[ModelInvocationAudit],
    output_audit: CharacterDraftOutputAudit,
    output_inspection: CharacterDraftStructureInspection,
) -> CharacterGenerationV2Result:
    if not isinstance(draft, CharacterDraft):
        return _failed(
            finalization_input,
            CharacterGenerationV2FailureReason.DRAFT_STRUCTURE_FAILURE,
            initial_call_count=initial_call_count,
            recovery_call_count=recovery_call_count,
            model_invocations=model_invocations,
            output_audit=output_audit,
            output_inspection=output_inspection,
        )
    naming_design = finalization_input.semantic.get("naming_design")
    naming_enforcement = "NOT_APPLICABLE"
    if isinstance(naming_design, Mapping):
        selected_name = naming_design.get("selected_name")
        if not isinstance(selected_name, str) or not selected_name.strip():
            return _failed(
                finalization_input,
                CharacterGenerationV2FailureReason.NAMING_VALIDATION_FAILURE,
                initial_call_count=initial_call_count,
                recovery_call_count=recovery_call_count,
                model_invocations=model_invocations,
                output_audit=output_audit,
                output_inspection=output_inspection,
            )
        if is_occupation_as_name(selected_name, draft.occupation):
            return _failed(
                finalization_input,
                CharacterGenerationV2FailureReason.NAMING_VALIDATION_FAILURE,
                initial_call_count=initial_call_count,
                recovery_call_count=recovery_call_count,
                model_invocations=model_invocations,
                output_audit=output_audit,
                output_inspection=output_inspection,
                naming_enforcement_status="REJECTED_OCCUPATION_COLLISION",
            )
        naming_enforcement = "PRESERVED" if draft.name == selected_name else "RESTORED"
        draft = replace(draft, name=selected_name)
    gender_requirement_data = finalization_input.semantic.get("gender_requirement")
    if gender_requirement_data is not None:
        try:
            if not isinstance(gender_requirement_data, Mapping):
                raise TypeError("gender_requirement must be a mapping")
            gender_requirement = ExplicitGenderRequirement.from_mapping(
                gender_requirement_data
            )
        except (TypeError, ValueError):
            return _failed(
                finalization_input,
                CharacterGenerationV2FailureReason.HARD_REQUIREMENT_VIOLATION,
                initial_call_count=initial_call_count,
                recovery_call_count=recovery_call_count,
                model_invocations=model_invocations,
                output_audit=output_audit,
                output_inspection=output_inspection,
            )
        if not gender_requirement.satisfied_by(draft.gender):
            return _failed(
                finalization_input,
                CharacterGenerationV2FailureReason.HARD_REQUIREMENT_VIOLATION,
                initial_call_count=initial_call_count,
                recovery_call_count=recovery_call_count,
                model_invocations=model_invocations,
                output_audit=output_audit,
                output_inspection=output_inspection,
            )
    requested_affiliation_id = finalization_input.semantic.get(
        "requested_affiliation_id"
    )
    if requested_affiliation_id is not None and (
        not isinstance(requested_affiliation_id, str)
        or not requested_affiliation_id
        or draft.faction_id != requested_affiliation_id
    ):
        return _failed(
            finalization_input,
            CharacterGenerationV2FailureReason.HARD_REQUIREMENT_VIOLATION,
            initial_call_count=initial_call_count,
            recovery_call_count=recovery_call_count,
            model_invocations=model_invocations,
            output_audit=output_audit,
            output_inspection=output_inspection,
        )
    return CharacterGenerationV2Result(
        status=CharacterGenerationV2Status.COMPLETED,
        draft=draft,
        audit=_audit(
            finalization_input,
            initial_call_count,
            recovery_call_count,
            model_invocations,
            output_audit,
            output_inspection,
            naming_enforcement,
        ),
    )


def _failed(
    finalization_input: CharacterFinalizationInputV1,
    reason: CharacterGenerationV2FailureReason,
    *,
    initial_call_count: int,
    recovery_call_count: int,
    model_invocations: list[ModelInvocationAudit],
    output_audit: CharacterDraftOutputAudit | None = None,
    output_inspection: CharacterDraftStructureInspection | None = None,
    naming_enforcement_status: str = "NOT_APPLICABLE",
    proposal_failure_code: str | None = None,
    proposal_failure_path: str | None = None,
    proposal_parse_shape: str | None = None,
    proposal_version: str | None = None,
) -> CharacterGenerationV2Result:
    return CharacterGenerationV2Result(
        status=CharacterGenerationV2Status.FAILED,
        failure_reason=reason,
        audit=_audit(
            finalization_input,
            initial_call_count,
            recovery_call_count,
            model_invocations,
            output_audit,
            output_inspection,
            naming_enforcement_status,
            proposal_failure_code=proposal_failure_code,
            proposal_failure_path=proposal_failure_path,
            proposal_parse_shape=proposal_parse_shape,
            proposal_version=proposal_version,
        ),
    )


def _audit(
    finalization_input: CharacterFinalizationInputV1,
    initial_call_count: int,
    recovery_call_count: int,
    model_invocations: list[ModelInvocationAudit],
    output_audit: CharacterDraftOutputAudit | None,
    output_inspection: CharacterDraftStructureInspection | None,
    naming_enforcement_status: str = "NOT_APPLICABLE",
    *,
    proposal_failure_code: str | None = None,
    proposal_failure_path: str | None = None,
    proposal_parse_shape: str | None = None,
    proposal_version: str | None = None,
) -> CharacterGenerationV2Audit:
    return CharacterGenerationV2Audit(
        request_id=finalization_input.request_id,
        spec_id=finalization_input.spec_id,
        spec_digest=finalization_input.spec_digest,
        initial_call_count=initial_call_count,
        recovery_call_count=recovery_call_count,
        model_invocations=tuple(model_invocations[:2]),
        draft_output_audit=output_audit,
        draft_output_inspection=output_inspection,
        naming_enforcement=naming_enforcement_status,
        proposal_failure_code=proposal_failure_code,
        proposal_failure_path=proposal_failure_path,
        proposal_parse_shape=proposal_parse_shape,
        proposal_version=proposal_version,
    )
