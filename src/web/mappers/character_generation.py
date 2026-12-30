from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from agents.canon_checker import CanonCheckReport, CanonCheckStatus
from agents.character_generation import CharacterDraft
from agents.evaluation.models import EvaluationOutcome, EvaluationResult
from agents.models import (
    ModelInvocationAudit,
    ModelUsage,
    summarize_model_usage,
)
from character_intelligence.taste_guard import (
    DIRECTION_REVIEW_RULES,
    direction_notes,
    evaluate_concept_seed_set_taste,
)

from ..errors import WebApplicationError
from ..schemas.characters import (
    CanonBasisDTO,
    CharacterAffiliationContextDTO,
    CharacterDraftDTO,
    CharacterDraftProposalDTO,
    CharacterGenerationProposalResponseDTO,
    CharacterGenerationRequestDTO,
    CharacterGenerationResponseDTO,
    CharacterIntentDTO,
    CharacterPlanDTO,
    CombatDTO,
    CombatRoleProfileDTO,
    ConceptCandidateDTO,
    ConceptSelectionDTO,
    ContractRecoveryDTO,
    GenerationAuditDTO,
    PipelineStepDTO,
    RawCharacterResultDTO,
    RepairDTO,
)
from ..schemas.common import (
    ErrorAuditDTO,
    ErrorBodyDTO,
    ErrorResponseDTO,
    ModelAttemptDTO,
    ModelInvocationDTO,
    ModelUsageDTO,
    ModelUsageSummaryDTO,
    ValidatorResultDTO,
)
from ..schemas.validation import (
    CanonValidationDTO,
    CanonValidationSummaryDTO,
    CharacterDraftProposalValidationResponseDTO,
    CharacterValidationResponseDTO,
    ValidationSummaryDTO,
)
from ..services.character_generation_v2_production import (
    CharacterGenerationApplicationResult,
    CharacterGenerationProposalApplicationResult,
)
from ..services.character_validation import CharacterValidationApplicationResult


def _usage(value: ModelUsage | None) -> ModelUsageDTO | None:
    if value is None:
        return None
    return ModelUsageDTO(
        input_tokens=value.input_tokens,
        output_tokens=value.output_tokens,
        total_tokens=value.total_tokens,
        cached_input_tokens=value.cached_input_tokens,
        cache_miss_input_tokens=value.cache_miss_input_tokens,
        reasoning_tokens=value.reasoning_tokens,
        visible_output_tokens=value.visible_output_tokens,
    )


def _plain_json_value(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _plain_json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain_json_value(item) for item in value]
    return value


def to_model_invocation(value: ModelInvocationAudit) -> ModelInvocationDTO:
    return ModelInvocationDTO(
        provider=value.provider,
        model=value.model,
        turn_number=value.turn_number,
        outcome=value.outcome,
        latency_ms=value.latency_ms,
        retry_count=value.retry_count,
        finish_reason=value.finish_reason,
        tool_call_count=value.tool_call_count,
        usage=_usage(value.usage),
        purpose=value.purpose,
        response_contract=value.response_contract,
        provider_status_code=value.provider_status_code,
        provider_retryable=value.provider_retryable,
        provider_request_id=value.provider_request_id,
        retry_after_seconds=value.retry_after_seconds,
        suggested_wait_seconds=value.suggested_wait_seconds,
        rate_limit_category=value.rate_limit_category,
        upstream_status=value.upstream_status,
        upstream_error_type=value.upstream_error_type,
        upstream_error_code=value.upstream_error_code,
        upstream_error_param=value.upstream_error_param,
        logical_invocation_index=value.logical_invocation_index,
        started_offset_ms=value.started_offset_ms,
        completed_offset_ms=value.completed_offset_ms,
        remaining_budget_at_start_ms=value.remaining_budget_at_start_ms,
        attempts_started=value.attempts_started,
        attempts_completed=value.attempts_completed,
        effective_thinking_mode=value.effective_thinking_mode,
        effective_reasoning_effort=value.effective_reasoning_effort,
        effective_max_output_tokens=value.effective_max_output_tokens,
        attempt_latency_ms=value.attempt_latency_ms,
        retry_wait_ms=value.retry_wait_ms,
        time_to_first_token_ms=value.time_to_first_token_ms,
        provider_queue_ms=value.provider_queue_ms,
        timeout_classification=value.timeout_classification,
        retry_stop_reason=value.retry_stop_reason,
        logical_stage=value.logical_stage,
        route_role=value.route_role,
        failover_trigger=value.failover_trigger,
        failover_count=value.failover_count,
        original_provider=value.original_provider,
        original_model=value.original_model,
        attempt_index=value.attempt_index,
        resumed_from_checkpoint=value.resumed_from_checkpoint,
        contract_diagnostics=(
            _plain_json_value(value.contract_diagnostics)
            if isinstance(value.contract_diagnostics, Mapping)
            else None
        ),
        attempts=[
            ModelAttemptDTO(
                attempt_number=item.attempt_number,
                outcome=item.outcome,
                latency_ms=item.latency_ms,
                error_code=item.error_code,
                provider_request_id=item.provider_request_id,
                http_status=item.http_status,
                finish_reason=item.finish_reason,
                usage=_usage(item.usage),
                logical_invocation_index=item.logical_invocation_index,
                provider_attempt_index=item.provider_attempt_index,
                started_offset_ms=item.started_offset_ms,
                completed_offset_ms=item.completed_offset_ms,
                remaining_budget_at_start_ms=item.remaining_budget_at_start_ms,
                effective_attempt_timeout_ms=item.effective_attempt_timeout_ms,
                retry_reason=item.retry_reason,
                attempt_latency_ms=item.attempt_latency_ms,
                retry_wait_ms=item.retry_wait_ms,
                time_to_first_token_ms=item.time_to_first_token_ms,
                provider_queue_ms=item.provider_queue_ms,
                effective_thinking_mode=item.effective_thinking_mode,
                effective_reasoning_effort=item.effective_reasoning_effort,
                effective_max_output_tokens=item.effective_max_output_tokens,
                timeout_classification=item.timeout_classification,
                retry_stop_reason=item.retry_stop_reason,
            )
            for item in value.attempts
        ],
    )


def to_usage_summary(values: tuple[ModelInvocationAudit, ...]) -> ModelUsageSummaryDTO:
    summary = summarize_model_usage(values)
    return ModelUsageSummaryDTO(
        invocation_count=summary.invocation_count,
        reported_usage_count=summary.reported_usage_count,
        known_input_tokens=summary.known_input_tokens,
        known_output_tokens=summary.known_output_tokens,
        known_total_tokens=summary.known_total_tokens,
        complete=summary.complete,
        cached_input_tokens=summary.cached_input_tokens,
        cache_miss_input_tokens=summary.cache_miss_input_tokens,
        reasoning_tokens=summary.reasoning_tokens,
        visible_output_tokens=summary.visible_output_tokens,
    )


def _draft(value: CharacterDraft) -> CharacterDraftDTO:
    return CharacterDraftDTO.model_validate(value.to_dict())


def _plan(value: Any) -> CharacterPlanDTO | None:
    if value is None:
        return None
    payload = value.to_dict()
    intent_payload = dict(payload["parsed_intent"])
    # Keep the established public V1 plan DTO stable; V2's typed constraints
    # remain in the audit's raw plan projection and the generated draft.
    for v2_only_key in (
        "gender_requirement",
        "requested_sub_unit",
        "playable",
        "rarity_tier",
        "legal_age_status",
    ):
        intent_payload.pop(v2_only_key, None)
    return CharacterPlanDTO(
        parsed_intent=CharacterIntentDTO.model_validate(intent_payload),
        combat_role_profile=payload["combat_role_profile"],
        generation_constraints=payload["generation_constraints"],
        recommended_traits=payload["recommended_traits"],
        expected_affiliation_id=payload.get("expected_affiliation_id"),
        affiliation_context=(
            CharacterAffiliationContextDTO.model_validate(payload["affiliation_context"])
            if payload.get("affiliation_context") is not None
            else None
        ),
    )


def _canon_basis(value: CharacterDraft) -> list[CanonBasisDTO]:
    return [CanonBasisDTO.model_validate(item.to_dict()) for item in value.canon_basis]


def _status(value: str) -> str:
    return {"pass": "passed", "warn": "warning", "fail": "failed"}.get(value, "not_available")


def _canon_validators(report: CanonCheckReport) -> list[ValidatorResultDTO]:
    if not report.findings:
        return [
            ValidatorResultDTO(
                name="canon_checker",
                status=_status(report.status.value),
                message="CanonChecker returned a clean report.",
            )
        ]
    return [
        ValidatorResultDTO(
            name="canon_checker",
            status=_status(report.status.value),
            code=finding.code.value,
            severity=finding.severity.value,
            blocking=finding.severity.value == "error",
            field_path=finding.field_path,
            message=finding.message,
            evidence_ids=list(finding.evidence_ids),
        )
        for finding in report.findings
    ]


def _evaluation_validators(result: EvaluationResult) -> list[ValidatorResultDTO]:
    if not result.findings:
        return [
            ValidatorResultDTO(
                name="evaluation_runner",
                status=_evaluation_status(result.outcome),
                message="EvaluationRunner returned no findings.",
            )
        ]
    return [
        ValidatorResultDTO(
            name=finding.validator_id,
            status=(
                "failed"
                if finding.blocking or finding.severity.casefold() == "error"
                else "warning"
            ),
            code=finding.code,
            severity=finding.severity,
            blocking=finding.blocking,
            field_path=finding.field_path,
            message=finding.message,
        )
        for finding in result.findings
    ]


def _evaluation_status(outcome: EvaluationOutcome) -> str:
    return {
        EvaluationOutcome.PASS: "passed",
        EvaluationOutcome.WARN: "warning",
        EvaluationOutcome.FAIL: "failed",
    }.get(outcome, "not_available")


def _repair(result: CharacterGenerationApplicationResult) -> RepairDTO:
    repair = result.authoring.repair_result
    return RepairDTO(
        repair_performed=repair.repair_attempted,
        repair_attempts=repair.repair_attempt,
        status=repair.status.value,
        repair_succeeded=repair.repair_succeeded,
        changed_fields=list(repair.changed_fields),
        initial_status=repair.initial_check.status.value,
        final_status=repair.final_check.status.value,
        failure_code=None if repair.repair_succeeded else repair.status.value,
    )


def _pipeline(result: CharacterGenerationApplicationResult) -> list[PipelineStepDTO]:
    accounting = result.call_accounting
    repair = result.authoring.repair_result
    canon = result.authoring.final_check.status
    evaluation = result.evaluation.outcome
    naming_warnings = _naming_quality_validators(result)
    naming_detail = "Planner naming design was unavailable."
    if result.naming_design is not None:
        naming_detail = f"硬约束通过；{result.naming_design.owner.value} 拥有冻结名字。"
        if naming_warnings:
            naming_detail += f" {len(naming_warnings)} 项 DESIGN_WARNING，质量待人工审阅。"
        else:
            naming_detail += " 命名质量仍待人工审阅。"
    repair_status = (
        "skipped"
        if not repair.repair_attempted
        else "repaired"
        if repair.repair_succeeded
        else "failed"
    )
    return [
        PipelineStepDTO(
            id="concept_search",
            label="Concept Search",
            status="passed",
            detail=f"{accounting.concept_search if accounting else 0} bounded search call(s).",
        ),
        PipelineStepDTO(
            id="concept_selector",
            label="Concept Selector",
            status="passed",
            detail=f"{accounting.selector if accounting else 0} selection call(s).",
        ),
        PipelineStepDTO(
            id="planner",
            label="Planner",
            status="passed",
            detail=f"{accounting.planner if accounting else 0} planning call(s).",
        ),
        PipelineStepDTO(
            id="naming",
            label="Naming Design",
            status="passed",
            detail=naming_detail,
        ),
        PipelineStepDTO(
            id="spec_freeze",
            label="Frozen Generation Spec",
            status="passed",
            detail=(
                f"Spec {result.workflow_audit.spec_id} was frozen before generation."
                if result.workflow_audit is not None
                else "V2 generation spec was frozen before generation."
            ),
        ),
        PipelineStepDTO(
            id="generation",
            label="V2 Generator",
            status="passed",
            detail="The shared V2 Generator returned a validated CharacterDraft.",
        ),
        PipelineStepDTO(
            id="evaluation",
            label="Evaluation",
            status="failed" if evaluation == EvaluationOutcome.FAIL else "passed",
            detail=f"Evaluation outcome: {evaluation.value}.",
        ),
        PipelineStepDTO(
            id="canon",
            label="Canon Check",
            status="failed" if canon == CanonCheckStatus.FAIL else "passed",
            detail=f"CanonChecker status: {canon.value}.",
        ),
        PipelineStepDTO(
            id="repair",
            label="Repair",
            status=repair_status,
            detail=f"Repair status: {repair.status.value}.",
        ),
        PipelineStepDTO(
            id="final",
            label="Final Candidate",
            status=(
                "failed"
                if result.authoring.final_status == CanonCheckStatus.FAIL
                or evaluation == EvaluationOutcome.FAIL
                else "passed"
            ),
            detail=f"Final authoring status: {result.authoring.final_status.value}.",
        ),
    ]


def _naming_quality_validators(
    result: CharacterGenerationApplicationResult | CharacterGenerationProposalApplicationResult,
) -> list[ValidatorResultDTO]:
    if result.naming_design is None:
        return []
    return [
        ValidatorResultDTO(
            name="naming_design",
            status="warning",
            code="NAMING_DESIGN_WARNING",
            severity="warning",
            blocking=False,
            field_path=(
                item.dimension
                if item.dimension.startswith("character_naming.")
                else "character_naming.candidates"
            ),
            message=item.observation,
        )
        for item in result.naming_design.quality_observations
        if item.status == "DESIGN_WARNING"
    ]


def _to_character_generation_response(
    payload: CharacterGenerationRequestDTO,
    result: CharacterGenerationApplicationResult | CharacterGenerationProposalApplicationResult,
) -> CharacterGenerationResponseDTO | CharacterGenerationProposalResponseDTO:
    if isinstance(result, CharacterGenerationProposalApplicationResult):
        return _to_character_generation_proposal_response(payload, result)
    draft = result.authoring.final_draft
    draft_dto = _draft(draft)
    repair = _repair(result)
    output_audit = result.generator_result.audit.draft_output_audit
    output_inspection = result.generator_result.audit.draft_output_inspection
    recovery_status = "not_attempted"
    if output_audit is not None and output_audit.recovery_requested:
        recovery_status = (
            "recovered"
            if output_audit.merge_status.value == "APPLIED"
            else "failed"
        )
    generation_audit = GenerationAuditDTO(
        request_id=result.request.request_id,
        tool_rounds=0,
        tool_calls=[],
        source_ids=[],
        reference_ids=[],
        normalized_fields=list(
            output_inspection.normalized_fields if output_inspection is not None else ()
        ),
        contract_recovery=ContractRecoveryDTO(
            status=recovery_status,
            attempted=bool(output_audit and output_audit.recovery_requested),
            missing_required=list(output_audit.requested_fields if output_audit else ()),
            unknown_fields=list(output_inspection.unknown_fields if output_inspection else ()),
            invalid_fields=(
                [output_inspection.failure_reason.value]
                if output_inspection is not None and output_inspection.failure_reason is not None
                else []
            ),
            recovered_fields=list(output_audit.returned_fields if output_audit else ()),
            discarded_unknown_fields=[],
        ),
    )
    canon_basis = _canon_basis(draft)
    validators = [
        ValidatorResultDTO(
            name="generation_runtime",
            status="passed",
            message="The V2 Generator returned a draft under the frozen Spec.",
        ),
        *_evaluation_validators(result.evaluation),
        *_canon_validators(result.authoring.final_check),
        *_naming_quality_validators(result),
    ]
    authoring_audit = {
        "initial_check": result.authoring.initial_check.to_dict(),
        "final_check": result.authoring.final_check.to_dict(),
        "repair": repair.model_dump(),
    }
    workflow = result.workflow_audit
    safe_generation_audit = {
        "route": result.route.value,
        "status": result.generator_result.status.value,
        "initial_call_count": result.generator_result.audit.initial_call_count,
        "recovery_call_count": result.generator_result.audit.recovery_call_count,
        "naming_enforcement": result.generator_result.audit.naming_enforcement,
        "planning_model_invocation_count": (
            len(workflow.planning_model_invocations) if workflow is not None else 0
        ),
        "spec_id": workflow.spec_id if workflow is not None else None,
        "spec_digest": workflow.spec_digest if workflow is not None else None,
        "selected_concept_id": workflow.selected_concept_id if workflow is not None else None,
        "resumed_from_stage": workflow.resumed_from_stage if workflow is not None else None,
        **(
            {
                "failover": {
                    "trigger": workflow.failover_trigger,
                    "count": workflow.failover_count,
                    "original_provider": workflow.original_provider,
                    "original_model": workflow.original_model,
                    "fallback_provider": workflow.fallback_provider,
                    "fallback_model": workflow.fallback_model,
                }
            }
            if workflow is not None and (workflow.failover_count or workflow.failover_trigger)
            else {}
        ),
        "call_accounting": (
            result.call_accounting.__dict__ if result.call_accounting is not None else {}
        ),
    }
    return CharacterGenerationResponseDTO(
        schema_version="web-character-generation/0.1",
        status="completed",
        request=payload,
        draft=draft_dto,
        plan=_plan(result.design_plan),
        combat=CombatDTO(
            combat_role_profile=CombatRoleProfileDTO.model_validate(
                draft.combat_role_profile.to_dict()
            ),
            skill_shadow_available=False,
            skill_shadow_status="not_available",
        ),
        canon_basis=canon_basis,
        validators=validators,
        repair=repair,
        model_invocations=[to_model_invocation(item) for item in result.model_invocations],
        usage_summary=to_usage_summary(tuple(result.model_invocations)),
        pipeline=_pipeline(result),
        audit=generation_audit,
        raw_data=RawCharacterResultDTO(
            draft=draft.to_dict(),
            plan=result.design_plan.to_dict(),
            generation_audit=safe_generation_audit,
            authoring_audit=authoring_audit,
        ),
    )


def to_character_generation_response(
    payload: CharacterGenerationRequestDTO,
    result: CharacterGenerationApplicationResult | CharacterGenerationProposalApplicationResult,
) -> CharacterGenerationResponseDTO | CharacterGenerationProposalResponseDTO:
    if payload.request_id is None:
        payload = payload.model_copy(update={"request_id": result.request.request_id})
    return _to_character_generation_response(payload, result)


def _to_character_generation_proposal_response(
    payload: CharacterGenerationRequestDTO,
    result: CharacterGenerationProposalApplicationResult,
) -> CharacterGenerationProposalResponseDTO:
    proposal = result.proposal
    rejected = proposal.generation_status.value == "REJECTED"
    pipeline_status = "failed" if rejected else "passed"
    naming_warnings = _naming_quality_validators(result)
    naming_detail = "命名硬约束已通过；质量仍待人工审阅。"
    if naming_warnings:
        naming_detail = (
            f"命名硬约束已通过；{len(naming_warnings)} 项 DESIGN_WARNING，"
            "质量待人工审阅。"
        )
    pipeline = [
        PipelineStepDTO(id="input", label="设计需求", status="passed", detail="设计需求已解析。"),
        PipelineStepDTO(id="concept_search", label="Concept Search", status="passed"),
        PipelineStepDTO(id="concept_selector", label="Concept Selector", status="passed"),
        PipelineStepDTO(id="planner", label="Planner", status="passed"),
        PipelineStepDTO(
            id="naming",
            label="Naming",
            status="passed",
            detail=naming_detail,
        ),
        PipelineStepDTO(id="spec_freeze", label="Frozen Generation Spec", status="passed"),
        PipelineStepDTO(
            id="generation",
            label="V2 Proposal Generator",
            status=pipeline_status,
            detail=(
                "内容未达到最低提案要求，未形成可审核角色草案。"
                if rejected
                else "已生成角色提案；正式 CharacterDraft 尚未创建。"
            ),
        ),
        PipelineStepDTO(
            id="canon",
            label="Canon Check",
            status="skipped",
            detail="提案阶段未运行 CanonChecker。",
        ),
        PipelineStepDTO(
            id="repair",
            label="Repair",
            status="skipped",
            detail="提案阶段不自动修补创作内容。",
        ),
        PipelineStepDTO(
            id="evaluation",
            label="Evaluation",
            status="skipped",
            detail="正式角色草案尚未提交审核。",
        ),
        PipelineStepDTO(
            id="final",
            label="Validated CharacterDraft",
            status="skipped",
            detail="需人工补充并提交正式校验。",
        ),
    ]
    validators = [
        ValidatorResultDTO(
            name="proposal_review",
            status="failed" if rejected else "warning",
            code="PROPOSAL_REJECTED" if rejected else "HUMAN_REVIEW_REQUIRED",
            severity="error" if rejected else "warning",
            blocking=rejected,
            message=(
                "提案内容不足或违反字段权限，不能进入正式角色草案。"
                if rejected
                else "提案待人工补充和审核；Canon 与设计评估尚未运行。"
            ),
        )
    ]
    validators.extend(
        ValidatorResultDTO(
            name="proposal_field_review",
            status=(
                "failed"
                if item.code.startswith("UNAUTHORIZED_")
                or item.code in {"CANON_VALUE_MISMATCH", "META_GAME_TERMINOLOGY_LEAK"}
                else "warning"
            ),
            code=item.code,
            severity=(
                "error"
                if item.code.startswith("UNAUTHORIZED_")
                or item.code in {"CANON_VALUE_MISMATCH", "META_GAME_TERMINOLOGY_LEAK"}
                else "warning"
            ),
            blocking=(
                item.code.startswith("UNAUTHORIZED_")
                or item.code in {"CANON_VALUE_MISMATCH", "META_GAME_TERMINOLOGY_LEAK"}
            ),
            field_path=item.field_path,
            message=(
                "档案正文含戏外游戏系统术语，请改写为戏内职务或战术描述。"
                if item.code == "META_GAME_TERMINOLOGY_LEAK"
                else f"提案字段需要人工处理：{item.code}。"
            ),
        )
        for item in proposal.field_issues
    )
    validators.extend(_naming_quality_validators(result))
    # Deterministic re-projection only: the same pure function the workflow already
    # used, so a human can see why a batch reads as one operating template or why
    # a direction never left the job. No model call and no new authority.
    concept_reports = evaluate_concept_seed_set_taste(
        result.concept_candidates,
        brief=payload.brief,
    )
    for concept_id, concept_report in concept_reports.items():
        for finding in concept_report.findings:
            if finding.rule_id not in DIRECTION_REVIEW_RULES:
                continue
            validators.append(ValidatorResultDTO(
                name="concept_direction_review",
                status="warning",
                code=finding.rule_id,
                severity="warning",
                blocking=False,
                field_path=finding.field_path,
                message=f"{concept_id}：{finding.message}",
            ))
    for concept_id, rule_id, field_path, message, _evidence in direction_notes(
        result.concept_candidates,
        brief=payload.brief,
    ):
        validators.append(ValidatorResultDTO(
            name="concept_direction_review",
            status="warning",
            code=rule_id,
            severity="warning",
            blocking=False,
            field_path=field_path,
            message=f"{concept_id}：{message}",
        ))
    taste_report = result.taste_guard_report
    taste_findings = taste_report.get("findings", ()) if isinstance(taste_report, Mapping) else ()
    if isinstance(taste_findings, (list, tuple)):
        for item in taste_findings:
            if not isinstance(item, Mapping):
                continue
            rule_id = item.get("rule_id")
            field_path = item.get("field_path")
            severity_value = item.get("severity")
            message = item.get("message")
            if not all(isinstance(value, str) for value in (rule_id, field_path, severity_value, message)):
                continue
            blocking = rule_id == "SLOP.META_GAME_TERMINOLOGY_LEAK"
            validators.append(ValidatorResultDTO(
                name="urban_taste_guard",
                status="failed" if blocking else "warning",
                code=rule_id,
                severity="error" if blocking else "warning",
                blocking=blocking,
                field_path=field_path,
                message=message,
            ))
    if result.semantic_intent_resolution is not None:
        for code in result.semantic_intent_resolution.diagnostics:
            validators.append(
                ValidatorResultDTO(
                    name="semantic_intent_resolution",
                    status="warning",
                    code=code,
                    severity="warning",
                    blocking=False,
                    message=f"语义意图校验已过滤无效模型提取项：{code}。",
                )
            )
    plan = _plan(result.design_plan)
    audit = {
        "route": result.route.value,
        "generation_status": result.generator_result.status.value,
        "proposal_version": proposal.proposal_version,
        "initial_call_count": result.generator_result.audit.initial_call_count,
        "recovery_call_count": result.generator_result.audit.recovery_call_count,
        "planning_model_invocation_count": len(result.workflow_audit.planning_model_invocations),
        "spec_id": result.workflow_audit.spec_id,
        "spec_digest": result.workflow_audit.spec_digest,
        "resumed_from_stage": result.workflow_audit.resumed_from_stage,
        **(
            {
                "failover": {
                    "trigger": result.workflow_audit.failover_trigger,
                    "count": result.workflow_audit.failover_count,
                    "original_provider": result.workflow_audit.original_provider,
                    "original_model": result.workflow_audit.original_model,
                    "fallback_provider": result.workflow_audit.fallback_provider,
                    "fallback_model": result.workflow_audit.fallback_model,
                }
            }
            if result.workflow_audit.failover_count
            or result.workflow_audit.failover_trigger
            else {}
        ),
        # Preserve Planner provenance separately from the editable draft name.
        **({"naming_design": result.naming_design.to_dict()} if result.naming_design else {}),
        "call_accounting": result.call_accounting.__dict__,
        "canon_checker_run": False,
        "evaluation_run": False,
        **(
            {"semantic_intent_resolution": result.semantic_intent_resolution.to_dict()}
            if result.semantic_intent_resolution is not None
            else {}
        ),
    }
    status = "rejected" if rejected else "review_required"
    return CharacterGenerationProposalResponseDTO(
        schema_version="web-character-generation-proposal/0.1",
        status=status,
        request=payload.model_copy(update={"concept_batch_id": result.concept_batch_id}),
        concept_batch_id=result.concept_batch_id,
        proposal=CharacterDraftProposalDTO.model_validate(proposal.to_dict()),
        plan=plan,
        concept_candidates=[
            ConceptCandidateDTO.model_validate({
                **seed.to_dict(),
                "status": (
                    "SELECTED"
                    if result.concept_selection is not None
                    and seed.concept_id == result.concept_selection.selected_concept_id
                    else "PROPOSED"
                ),
            })
            for seed in result.concept_candidates
        ],
        concept_selection=(
            ConceptSelectionDTO.model_validate(result.concept_selection.to_dict())
            if result.concept_selection is not None
            else None
        ),
        validators=validators,
        model_invocations=[to_model_invocation(item) for item in result.model_invocations],
        usage_summary=to_usage_summary(result.model_invocations),
        pipeline=pipeline,
        audit=audit,
    )


def to_character_draft_proposal_validation_response(
    *,
    status: str,
    missing_fields: tuple[str, ...] = (),
    draft: CharacterDraft | None = None,
    validation: CharacterValidationApplicationResult | None = None,
) -> CharacterDraftProposalValidationResponseDTO:
    validated = status == "VALIDATED"
    return CharacterDraftProposalValidationResponseDTO(
        schema_version="web-character-draft-proposal-validation/0.1",
        status="VALIDATED" if validated else "REVIEW_REQUIRED",
        missing_fields=list(missing_fields),
        draft=_draft(draft) if validated and draft is not None else None,
        validation=to_character_validation_response(validation) if validation is not None else None,
    )


def to_error_response(error: WebApplicationError) -> ErrorResponseDTO:
    audit = None
    if error.model_invocations:
        audit = ErrorAuditDTO(
            stage=error.stage,
            model_invocations=[to_model_invocation(item) for item in error.model_invocations],
        )
    return ErrorResponseDTO(
        error=ErrorBodyDTO(
            code=error.code,
            status_code=error.status_code,
            message=error.message,
            stage=error.stage,
            retryable=error.retryable,
            context_failure_reason=error.context_failure_reason,
            details=error.details,
            audit=audit,
        )
    )


def _validation_pipeline(result: CharacterValidationApplicationResult) -> list[PipelineStepDTO]:
    evaluation = result.evaluation.outcome
    canon = result.canon.status
    status = (
        "failed"
        if evaluation == EvaluationOutcome.FAIL or canon == CanonCheckStatus.FAIL
        else "passed"
    )
    return [
        PipelineStepDTO(
            id="input",
            label="Edited Draft Input",
            status="passed",
            detail="Draft parsed through the domain CharacterDraft contract.",
        ),
        PipelineStepDTO(
            id="evaluation",
            label="Evaluation",
            status="failed" if evaluation == EvaluationOutcome.FAIL else "passed",
            detail=f"Evaluation outcome: {evaluation.value}.",
        ),
        PipelineStepDTO(
            id="canon",
            label="Canon Check",
            status="failed" if canon == CanonCheckStatus.FAIL else "passed",
            detail=f"CanonChecker status: {canon.value}.",
        ),
        PipelineStepDTO(
            id="final",
            label="Validation Result",
            status=status,
            detail=f"Edited draft validation status: {status}.",
        ),
    ]


def to_character_validation_response(
    result: CharacterValidationApplicationResult,
) -> CharacterValidationResponseDTO:
    canon_findings = _canon_validators(result.canon)
    validators = [*_evaluation_validators(result.evaluation), *canon_findings]
    status = "failed" if any(item.status == "failed" for item in validators) else "passed"
    return CharacterValidationResponseDTO(
        schema_version="web-character-validation/0.1",
        status=status,
        request_id=result.request.request_id,
        draft_id=result.draft.draft_id,
        validators=validators,
        canon=CanonValidationDTO(
            status=_status(result.canon.status.value),
            checked_source_ids=list(result.canon.checked_source_ids),
            summary=CanonValidationSummaryDTO(
                errors=result.canon.summary.errors,
                warnings=result.canon.summary.warnings,
                infos=result.canon.summary.infos,
            ),
            findings=canon_findings,
        ),
        combat=CombatRoleProfileDTO.model_validate(result.draft.combat_role_profile.to_dict()),
        pipeline=_validation_pipeline(result),
        summary=ValidationSummaryDTO(
            status=status,
            blocking=result.evaluation.blocking or result.canon.status == CanonCheckStatus.FAIL,
            validator_count=len(validators),
            failed_count=sum(item.status == "failed" for item in validators),
            warning_count=sum(item.status == "warning" for item in validators),
        ),
    )


__all__ = [
    "to_character_generation_response",
    "to_character_validation_response",
    "to_error_response",
    "to_model_invocation",
]
