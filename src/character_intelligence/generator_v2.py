"""Thin V2 character realization over the shared model and B1C boundaries.

This module accepts B1B's frozen finalization input and a separately supplied
authoring-only guideline. It performs no planning, retrieval, action/tool
loop, Canon checking, or application routing.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from enum import Enum

from agents.errors import ModelError, ModelMalformedResponseError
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

CHARACTER_GENERATION_V2_SYSTEM_CONTRACT = """Realize the frozen character-generation semantics in the provided B1B finalization input.

The input is the sole semantic authority. Do not reinterpret a raw request,
re-plan, search, retrieve, call tools, or add facts from outside its bounded
evidence and reference context. Preserve the resolved direction and required
generation fields exactly. When naming_design contains selected_name, copy
that exact player-facing display name to CharacterDraft.name. The selected
name is frozen Planner- or user-owned input; do not translate, transliterate,
expand, or substitute another name form or an occupation/title.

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

Return only the root JSON object required by the shared CharacterDraft output
contract. Do not add an envelope, commentary, or markdown."""


CHARACTER_DRAFT_RECOVERY_SYSTEM_CONTRACT = """Complete one structural recovery for the provided B1C recovery input.

Return ONLY the explicitly requested fields listed in missing_fields. Do not
rewrite any field in original_partial_draft and do not add extra fields. Use
only the same frozen finalization authority: CANON_GROUNDED_ONLY fields must
use an authorized exact value, and UNAUTHORIZED fields must not be invented.
If canon_basis is among missing_fields, return it as an empty array. Do not
copy field-specific B1B evidence into generic basis entries. If name is among
missing_fields and naming_design contains selected_name, use that exact name.
Honor any explicit gender requirement in spec.hard_requirements for gender
fields being recovered; do not infer gender when no such requirement exists.
Do not reinterpret a raw request, re-plan, search, retrieve, or call tools.

Return only a root JSON object containing the requested missing fields."""


CHARACTER_GENERATION_V2_PROPOSAL_SYSTEM_CONTRACT = """Create an editable character proposal from the frozen B1B input.

The frozen input is the only semantic authority. Do not reinterpret the raw
request, re-plan, search, retrieve, call tools, add outside facts, or exceed
field_authorization_policy. Preserve explicit user constraints. Use only
authorized exact values for CANON_GROUNDED_ONLY fields and do not create
content for UNAUTHORIZED fields.

Respect naming_design.selected_name exactly when it is present. Preserve any
explicit gender requirement exactly; do not infer gender from a name,
appearance, clothing, or occupation. requested_affiliation_id and the
combat-role structure are program-owned from the frozen input and must not be
invented or returned as generated identifiers.

Do not output exact age, age range, age band, lifespan, or birth time. Use
legal_age_status only as minor, adult, or unknown; use unknown unless the
request or supported Canon establishes a different value. Unknown never means
adult, and known minor protections remain in force.

Missing creative fields are acceptable and remain for human review. Do not
fill omissions with placeholders or fabricated Canon basis. Relationship
ideas are prose proposals, not formal relationships or references. Visual
direction is an unvalidated proposal. The program will create IDs, structure,
default collections, and review diagnostics.

Return only the versioned JSON root object described by the Proposal contract.
Do not add markdown or surrounding prose."""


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

    def generate(self, finalization_input: CharacterFinalizationInputV1) -> CharacterGenerationV2Result:
        """Generate one Live proposal or a strict draft with bounded recovery."""

        if not isinstance(finalization_input, CharacterFinalizationInputV1):
            raise TypeError("finalization_input must be CharacterFinalizationInputV1")

        if self._proposal_mode:
            return self._generate_proposal(finalization_input)

        model_invocations: list[ModelInvocationAudit] = []
        initial_call_count = 1
        try:
            turn = self._model.generate(
                _generation_prompt(
                    finalization_input,
                    authoring_guideline=self._authoring_guideline,
                )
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
                )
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
                )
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
            return _failed(
                finalization_input,
                CharacterGenerationV2FailureReason.STRUCTURED_OUTPUT_FAILURE,
                initial_call_count=1,
                recovery_call_count=0,
                model_invocations=model_invocations,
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
) -> AgentPrompt:
    """Request the one-call versioned proposal used by Live generation."""

    return _prompt(
        finalization_input,
        system_contract=_with_authoring_guideline(
            CHARACTER_GENERATION_V2_PROPOSAL_SYSTEM_CONTRACT,
            authoring_guideline,
        )
        + "\n\n"
        + CHARACTER_DRAFT_PROPOSAL_V1_PROMPT_CONTRACT,
        payload=finalization_input.to_model_input(),
        response_format=CHARACTER_DRAFT_PROPOSAL_V1,
        invocation_purpose="generation",
        turn_number=1,
    )


def _generation_prompt(
    finalization_input: CharacterFinalizationInputV1,
    *,
    authoring_guideline: str,
) -> AgentPrompt:
    """Build the B1B prompt with the separate authoring-only guideline."""

    return _prompt(
        finalization_input,
        system_contract=_with_authoring_guideline(
            CHARACTER_GENERATION_V2_SYSTEM_CONTRACT,
            authoring_guideline,
        ),
        payload=finalization_input.to_model_input(),
        response_format="character_draft",
        invocation_purpose="generation",
        turn_number=1,
    )


def _recovery_prompt(
    recovery_input: CharacterDraftRecoveryInputV1,
    *,
    authoring_guideline: str,
) -> AgentPrompt:
    """Use B1C recovery input and the same non-factual authoring guidance."""

    return _prompt(
        recovery_input.finalization_input,
        system_contract=_with_authoring_guideline(
            CHARACTER_DRAFT_RECOVERY_SYSTEM_CONTRACT,
            authoring_guideline,
        ),
        payload=recovery_input.to_model_input(),
        response_format="character_draft_recovery",
        invocation_purpose="structural_recovery",
        turn_number=2,
    )


def _with_authoring_guideline(system_contract: str, guideline: str) -> str:
    """Attach the confirmed guidance as prompt policy, separate from Canon evidence."""

    return (
        system_contract
        + "\n\nAUTHORING_GUIDELINE-001 (authoring method, not an in-world fact):\n\n"
        + guideline
    )


def _prompt(
    finalization_input: CharacterFinalizationInputV1,
    *,
    system_contract: str,
    payload: Mapping[str, object],
    response_format: str,
    invocation_purpose: str,
    turn_number: int,
) -> AgentPrompt:
    # AgentPrompt requires NPC views for compatibility. LiveLLMAdapter sends
    # only authoring_payload on this path, so these fixed sentinels are never
    # provider-visible and cannot smuggle runtime or identity context.
    return AgentPrompt(
        system_contract=system_contract,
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
        proposal_version=proposal_version,
    )
