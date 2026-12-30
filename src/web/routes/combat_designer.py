"""HTTP routes for Combat Designer V2, replacing the single-skill playground."""

from __future__ import annotations

import ipaddress
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import JSONResponse

from ..errors import WebApplicationError
from ..local_access import require_local_studio_request
from ..services.combat_design_guide import read_combat_design_guide
from ..services.combat_designer import CombatSkillKitDesignerApplication

# INVARIANT: 访问控制挂在 router 级，而不是逐端点手写。
# WHY: 原先 46 个端点中只有 12 个显式调用了守卫，其余 34 个（含 6 个 LLM
# 端点）对非回环客户端完全开放。router 级依赖保证新增端点默认受保护。
router = APIRouter(
    prefix="/combat-designer",
    tags=["combat-designer"],
    dependencies=[Depends(require_local_studio_request)],
)


def _service(request: Request) -> CombatSkillKitDesignerApplication:
    return request.app.state.combat_designer


@router.get("/characters")
def list_characters(request: Request) -> dict[str, Any]:
    return _service(request).list_characters()


@router.get("/design-guide")
def get_combat_design_guide() -> dict[str, Any]:
    return read_combat_design_guide()


@router.get("/provider-budget")
def provider_budget_status(request: Request) -> dict[str, Any]:
    return _service(request).provider_budget_status()


@router.get("/drafts")
def list_drafts(request: Request) -> dict[str, Any]:
    return _service(request).list_drafts()


@router.get("/drafts/{draft_id}")
def get_draft(draft_id: str, request: Request) -> dict[str, Any]:
    return _service(request).get_draft(draft_id)


@router.get("/authoring-drafts")
def list_authoring_drafts(character_id: str, request: Request) -> dict[str, Any]:
    return {
        "schema_version": "combat-authoring-drafts/1.0",
        "character_id": character_id,
        "drafts": _service(request).list_authoring_drafts_for_character(character_id),
    }


@router.post("/authoring-drafts")
def create_authoring_draft(payload: dict[str, Any], request: Request) -> Any:
    service = _service(request)
    return service.create_authoring_draft(payload)


@router.post("/authoring-drafts/{draft_id}/copy", status_code=201)
def copy_authoring_draft(draft_id: str, payload: dict[str, Any], request: Request) -> dict[str, Any]:
    return _service(request).copy_authoring_draft(draft_id, payload)


@router.patch("/authoring-drafts/{draft_id}/name")
def rename_authoring_draft(draft_id: str, payload: dict[str, Any], request: Request) -> dict[str, Any]:
    return _service(request).rename_authoring_draft(draft_id, payload)


@router.delete("/authoring-drafts/{draft_id}")
def delete_authoring_draft(
    draft_id: str,
    payload: dict[str, Any],
    request: Request,
) -> dict[str, Any]:
    return _service(request).delete_authoring_draft(draft_id, payload)


@router.get("/authoring-drafts/{draft_id}")
def get_authoring_draft_by_id(draft_id: str, request: Request) -> dict[str, Any]:
    return _service(request).get_authoring_draft_by_id(draft_id)


@router.post("/authoring-drafts/{draft_id}/fill-from-ai")
def fill_authoring_draft_from_ai(draft_id: str, payload: dict[str, Any], request: Request) -> dict[str, Any]:
    return _service(request).fill_authoring_draft_from_ai(draft_id, payload)


@router.post("/authoring-drafts/{draft_id}/finalize")
def finalize_authoring_draft_by_id(
    draft_id: str,
    payload: dict[str, Any],
    request: Request,
) -> dict[str, Any]:
    return _service(request).finalize_authoring_draft_by_id(draft_id, payload)


@router.post("/authoring-drafts/{draft_id}/compile")
def compile_authoring_draft_by_id(
    draft_id: str,
    payload: dict[str, Any],
    request: Request,
) -> dict[str, Any]:
    return _service(request).compile_authoring_draft_by_id(draft_id, payload)


@router.post("/authoring-drafts/{draft_id}/publish-creative-design")
def publish_authoring_creative_design_by_id(
    draft_id: str,
    payload: dict[str, Any],
    request: Request,
) -> dict[str, Any]:
    response, updated_canon_record = _service(request).publish_authoring_creative_design_to_canon(
        draft_id, payload,
    )
    canon_service = getattr(request.app.state, "canon", None) or getattr(request.app.state, "canon_service", None)
    character_id = response.get("character_id")
    if canon_service is not None and isinstance(character_id, str) and hasattr(canon_service, "replace_character_record"):
        try:
            canon_service.replace_character_record(character_id, updated_canon_record)
        except Exception:
            pass
    return response


@router.put("/authoring-drafts/{draft_id}")
def update_authoring_draft_by_id(
    draft_id: str,
    payload: dict[str, Any],
    request: Request,
) -> dict[str, Any]:
    return _service(request).update_authoring_draft_by_id(draft_id, payload)


@router.post("/drafts", status_code=201)
def create_draft(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    return _service(request).create_draft(payload)


@router.put("/drafts/{draft_id}")
def update_draft(draft_id: str, payload: dict[str, Any], request: Request) -> dict[str, Any]:
    return _service(request).update_draft(draft_id, payload)


@router.post("/drafts/{draft_id}/review")
def save_draft_review(draft_id: str, payload: dict[str, Any], request: Request) -> dict[str, Any]:
    return _service(request).persist_review(draft_id, payload.get("expected_revision"))


@router.post("/evaluate")
def evaluate_kit(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    return _service(request).evaluate(payload.get("kit"))


@router.post("/simulate")
def simulate(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    return _service(request).simulate(payload)


@router.post("/ai/generate")
def generate_with_ai(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    return _service(request).generate_with_ai(payload)


@router.post("/ai/generation-runs", status_code=202)
def start_ai_generation(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    return _service(request).start_ai_generation(payload)


@router.get("/ai/generation-runs/latest")
def latest_ai_generation_run(
    character_id: str, request: Request,
    generation_contract: str | None = None,
    authoring_draft_id: str | None = None,
    source_fingerprint: str | None = None,
) -> dict[str, Any] | None:
    return _service(request).latest_ai_generation_run(
        character_id, generation_contract=generation_contract,
        authoring_draft_id=authoring_draft_id, source_fingerprint=source_fingerprint,
    )


@router.get("/ai/generation-runs/history")
def design_first_generation_history(character_id: str, request: Request) -> dict[str, Any]:
    return {
        "schema_version": "combat-design-first-history/1.0",
        "character_id": character_id,
        "runs": _service(request).list_design_first_generation_history(character_id),
    }


@router.get("/ai/generation-runs/{run_id}")
def get_ai_generation_run(run_id: str, request: Request) -> dict[str, Any]:
    return _service(request).get_ai_generation_run(run_id)


@router.post("/ai/generation-runs/{run_id}/transport-budget/extend")
def extend_provider_transport_budget(run_id: str, payload: dict[str, Any], request: Request) -> dict[str, Any]:
    return _service(request).extend_provider_transport_budget(run_id, payload)


@router.post("/ai/generation-runs/{run_id}/design-first-review")
def review_design_first_generation_run(
    run_id: str,
    payload: dict[str, Any],
    request: Request,
) -> dict[str, Any]:
    return _service(request).review_design_first_generation_run(run_id, payload)


@router.post("/ai/generation-runs/{run_id}/authoring-direct-review")
def review_authoring_direct_generation_run(
    run_id: str,
    payload: dict[str, Any],
    request: Request,
) -> dict[str, Any]:
    return _service(request).review_authoring_direct_generation_run(run_id, payload)


@router.post("/ai/generation-runs/{run_id}/design-first-aesthetic-proposals")
def propose_design_first_aesthetics(run_id: str, payload: dict[str, Any], request: Request) -> dict[str, Any]:
    return _service(request).propose_design_first_aesthetics(run_id, payload)


@router.post("/ai/generation-runs/{run_id}/design-first-revise")
def revise_design_first_proposal(run_id: str, payload: dict[str, Any], request: Request) -> dict[str, Any]:
    return _service(request).revise_design_first_proposal(run_id, payload)


@router.post("/ai/generation-runs/{run_id}/recover-authoring-name-attempts")
def recover_authoring_name_attempts(run_id: str, request: Request) -> dict[str, Any]:
    return _service(request).recover_authoring_name_attempts(run_id)


@router.post("/ai/generation-runs/{run_id}/authoring-draft/candidate-impact")
def review_v6_candidate_impact(
    run_id: str,
    payload: dict[str, Any],
    request: Request,
) -> dict[str, Any]:
    return _service(request).review_v6_candidate_impact(run_id, payload)


@router.post("/ai/generation-runs/{run_id}/authoring-draft/apply-candidate")
def apply_v6_candidate(
    run_id: str,
    payload: dict[str, Any],
    request: Request,
) -> dict[str, Any]:
    return _service(request).apply_v6_candidate(run_id, payload)


@router.get("/ai/generation-runs/{run_id}/authoring-draft")
def get_authoring_draft(run_id: str, request: Request) -> dict[str, Any] | None:
    return _service(request).get_authoring_draft(run_id)


@router.put("/ai/generation-runs/{run_id}/authoring-draft")
def update_authoring_draft(run_id: str, payload: dict[str, Any], request: Request) -> dict[str, Any]:
    return _service(request).update_authoring_draft(run_id, payload)


@router.post("/ai/generation-runs/{run_id}/authoring-draft/upgrade-c3")
def upgrade_authoring_c3(run_id: str, payload: dict[str, Any], request: Request) -> dict[str, Any]:
    return _service(request).upgrade_authoring_c3(run_id, payload)


@router.post("/ai/generation-runs/{run_id}/authoring-draft/finalize")
def finalize_authoring_draft(run_id: str, payload: dict[str, Any], request: Request) -> dict[str, Any]:
    return _service(request).finalize_authoring_draft(run_id, payload)


@router.post("/ai/generation-runs/{run_id}/authoring-draft/recover")
def recover_authoring_draft(run_id: str, payload: dict[str, Any], request: Request) -> dict[str, Any]:
    _require_loopback_request(request)
    return _service(request).recover_authoring_draft(run_id, payload.get("artifact_id"))


@router.post("/ai/generation-runs/{run_id}/authoring-draft/propose-skill")
def propose_authoring_skill(run_id: str, payload: dict[str, Any], request: Request) -> dict[str, Any]:
    return _service(request).propose_authoring_skill(run_id, payload)


@router.post(
    "/ai/generation-runs/{run_id}/authoring-draft/proposals/{attempt_id}/typed-review"
)
def review_v6_skill_revision(
    run_id: str,
    attempt_id: str,
    payload: dict[str, Any],
    request: Request,
) -> dict[str, Any]:
    return _service(request).review_v6_skill_revision(run_id, attempt_id, payload)


@router.post("/ai/generation-runs/{run_id}/authoring-draft/propose-mechanic-recovery")
def propose_authoring_mechanic_recovery(
    run_id: str,
    payload: dict[str, Any],
    request: Request,
) -> dict[str, Any]:
    return _service(request).propose_authoring_mechanic_recovery(run_id, payload)


@router.get("/ai/generation-runs/{run_id}/authoring-draft/review-repair")
def get_authoring_review_repair(run_id: str, request: Request) -> dict[str, Any] | None:
    return _service(request).get_authoring_review_repair(run_id)


@router.post("/ai/generation-runs/{run_id}/authoring-draft/review-repair")
def start_authoring_review_repair(run_id: str, payload: dict[str, Any], request: Request) -> dict[str, Any]:
    return _service(request).start_authoring_review_repair(run_id, payload)


@router.post("/ai/generation-runs/{run_id}/authoring-draft/review-repair/{repair_id}/step")
def step_authoring_review_repair(run_id: str, repair_id: str, payload: dict[str, Any], request: Request) -> dict[str, Any]:
    return _service(request).step_authoring_review_repair(run_id, repair_id, payload)


@router.post("/ai/generation-runs/{run_id}/authoring-draft/review-repair/{repair_id}/apply")
def apply_authoring_review_repair(run_id: str, repair_id: str, payload: dict[str, Any], request: Request) -> dict[str, Any]:
    return _service(request).apply_authoring_review_repair(run_id, repair_id, payload)


@router.post("/ai/generation-runs/{run_id}/authoring-draft/review-repair/{repair_id}/discard")
def discard_authoring_review_repair(run_id: str, repair_id: str, request: Request) -> dict[str, Any]:
    return _service(request).discard_authoring_review_repair(run_id, repair_id)


@router.post("/ai/generation-runs/{run_id}/authoring-draft/propose-numeric")
def propose_authoring_numeric(run_id: str, payload: dict[str, Any], request: Request) -> dict[str, Any]:
    return _service(request).propose_authoring_numeric(run_id, payload)


@router.post("/ai/generation-runs/{run_id}/authoring-draft/numeric-proposals/{attempt_id}/validate")
def validate_authoring_numeric_proposal(run_id: str, attempt_id: str, payload: dict[str, Any], request: Request) -> dict[str, Any]:
    return _service(request).validate_authoring_numeric_proposal(run_id, attempt_id, payload)


@router.post("/ai/generation-runs/{run_id}/authoring-draft/numeric-proposals/{attempt_id}/decisions/{decision_id}")
def review_authoring_mechanic_decision(run_id: str, attempt_id: str, decision_id: str, payload: dict[str, Any], request: Request) -> dict[str, Any]:
    return _service(request).review_authoring_mechanic_decision(run_id, attempt_id, decision_id, payload)


@router.post(
    "/ai/generation-runs/{run_id}/authoring-draft/proposals/{attempt_id}/constellations/resolve"
)
def resolve_authoring_constellation_proposal(
    run_id: str,
    attempt_id: str,
    payload: dict[str, Any],
    request: Request,
) -> dict[str, Any]:
    return _service(request).resolve_authoring_constellation_proposal(run_id, attempt_id, payload)


@router.put(
    "/ai/generation-runs/{run_id}/authoring-draft/proposals/{attempt_id}/constellations/{target_id}"
)
def update_authoring_constellation_proposal(
    run_id: str,
    attempt_id: str,
    target_id: str,
    payload: dict[str, Any],
    request: Request,
) -> dict[str, Any]:
    return _service(request).update_authoring_constellation_proposal(
        run_id, attempt_id, target_id, payload
    )


@router.post("/ai/generation-runs/{run_id}/authoring-draft/proposals/{attempt_id}/constellations/review")
def review_authoring_constellation_mechanic(
    run_id: str, attempt_id: str, payload: dict[str, Any], request: Request,
) -> dict[str, Any]:
    return _service(request).review_authoring_constellation_mechanic(run_id, attempt_id, payload)


@router.post("/ai/generation-runs/{run_id}/authoring-draft/propose-name")
def propose_authoring_name(run_id: str, payload: dict[str, Any], request: Request) -> dict[str, Any]:
    return _service(request).propose_authoring_name(run_id, payload)


@router.put("/ai/generation-runs/{run_id}/authoring-draft/name-proposals/{attempt_id}/items/{target_id}")
def update_authoring_name_candidate(
    run_id: str,
    attempt_id: str,
    target_id: str,
    payload: dict[str, Any],
    request: Request,
) -> dict[str, Any]:
    return _service(request).update_authoring_name_candidate(run_id, attempt_id, target_id, payload)


@router.post("/ai/generation-runs/{run_id}/authoring-draft/name-proposals/{attempt_id}/apply")
def apply_authoring_name_proposal(
    run_id: str,
    attempt_id: str,
    payload: dict[str, Any],
    request: Request,
) -> dict[str, Any]:
    return _service(request).apply_authoring_name_proposal(run_id, attempt_id, payload)


@router.post("/ai/generation-runs/{run_id}/authoring-draft/proposals/{attempt_id}/reject")
def reject_authoring_proposal(run_id: str, attempt_id: str, request: Request) -> dict[str, Any]:
    return _service(request).reject_authoring_proposal(run_id, attempt_id)


@router.post("/ai/generation-runs/{run_id}/cancel")
def cancel_ai_generation_run(run_id: str, request: Request) -> dict[str, Any]:
    return _service(request).cancel_ai_generation_run(run_id)


@router.post("/ai/generation-runs/{run_id}/resume", status_code=202)
def resume_ai_generation_run(run_id: str, request: Request, payload: dict[str, Any] | None = None) -> dict[str, Any]:
    return _service(request).resume_ai_generation_run(run_id, payload)


@router.post("/ai/generation-runs/{run_id}/replay-stage-c")
def replay_stage_c_response(run_id: str, request: Request) -> JSONResponse:
    _require_loopback_request(request)
    result = _service(request).replay_numeric_stage_response(run_id)
    status_code = 202 if result["status"] in {"QUEUED", "RUNNING"} else 200
    return JSONResponse(status_code=status_code, content=result)


@router.post("/ai/generation-runs/{run_id}/replay-stage")
def replay_stage_response(run_id: str, payload: dict[str, Any], request: Request) -> JSONResponse:
    _require_loopback_request(request)
    stage = payload.get("stage")
    if not isinstance(stage, str):
        raise WebApplicationError(
            "COMBAT_SKILLKIT_DIAGNOSTIC_STAGE_REQUIRED",
            "离线重放需要明确指定失败阶段。",
            status_code=400,
            stage="generation_diagnostics",
            retryable=False,
        )
    rebuild = payload.get("rebuild_growth_from_anchors", False)
    if not isinstance(rebuild, bool) or (rebuild and stage != "numeric_constellations"):
        raise WebApplicationError(
            "COMBAT_SKILLKIT_DIAGNOSTIC_GROWTH_CONSENT_INVALID", "重算成长曲线仅适用于数值校准阶段。",
            status_code=400, stage="generation_diagnostics", retryable=False,
        )
    result = _service(request).replay_stage_response(run_id, stage, rebuild_growth_from_anchors=rebuild)
    status_code = 202 if result["status"] in {"QUEUED", "RUNNING"} else 200
    return JSONResponse(status_code=status_code, content=result)


@router.get("/ai/generation-runs/{run_id}/stage-b-repair")
def get_stage_b_repair_workspace(run_id: str, request: Request) -> dict[str, Any]:
    _require_loopback_request(request)
    return _service(request).get_stage_b_repair_workspace(run_id)


@router.put("/ai/generation-runs/{run_id}/stage-b-repair")
def save_stage_b_repair_workspace(
    run_id: str,
    payload: dict[str, Any],
    request: Request,
) -> dict[str, Any]:
    _require_loopback_request(request)
    return _service(request).save_stage_b_repair_workspace(run_id, payload)


@router.post("/ai/generation-runs/{run_id}/stage-b-repair/validate")
def validate_stage_b_repair_workspace(
    run_id: str,
    payload: dict[str, Any],
    request: Request,
) -> dict[str, Any]:
    _require_loopback_request(request)
    return _service(request).validate_stage_b_repair_workspace(run_id, payload)


@router.post("/ai/generation-runs/{run_id}/stage-b-repair/apply")
def apply_stage_b_repair_workspace(
    run_id: str,
    payload: dict[str, Any],
    request: Request,
) -> dict[str, Any]:
    _require_loopback_request(request)
    return _service(request).apply_stage_b_repair_workspace(run_id, payload)


@router.get("/ai/generation-runs/{run_id}/stage-c-repair")
def get_stage_c_repair_workspace(run_id: str, request: Request) -> dict[str, Any]:
    _require_loopback_request(request)
    return _service(request).get_stage_c_repair_workspace(run_id)


@router.put("/ai/generation-runs/{run_id}/stage-c-repair")
def save_stage_c_repair_workspace(
    run_id: str,
    payload: dict[str, Any],
    request: Request,
) -> dict[str, Any]:
    _require_loopback_request(request)
    return _service(request).save_stage_c_repair_workspace(run_id, payload)


@router.post("/ai/generation-runs/{run_id}/stage-c-repair/validate")
def validate_stage_c_repair_workspace(
    run_id: str,
    payload: dict[str, Any],
    request: Request,
) -> dict[str, Any]:
    _require_loopback_request(request)
    return _service(request).validate_stage_c_repair_workspace(run_id, payload)


@router.post("/ai/generation-runs/{run_id}/stage-c-repair/apply")
def apply_stage_c_repair_workspace(
    run_id: str,
    payload: dict[str, Any],
    request: Request,
) -> dict[str, Any]:
    _require_loopback_request(request)
    result = _service(request).apply_stage_c_repair_workspace(run_id, payload)
    status_code = 202 if result["status"] in {"QUEUED", "RUNNING"} else 200
    return JSONResponse(status_code=status_code, content=result)


@router.delete("/ai/generation-runs/{run_id}/diagnostic-artifact")
def delete_stage_c_artifact(run_id: str, request: Request) -> dict[str, Any]:
    _require_loopback_request(request)
    return _service(request).delete_numeric_response_artifact(run_id)


@router.get("/characters/{character_id}")
def get_character(character_id: str, request: Request) -> dict[str, Any]:
    return _service(request).get_character(character_id)


@router.post("/drafts/{draft_id}/writeback-preview")
def preview_writeback(draft_id: str, payload: dict[str, Any], request: Request) -> dict[str, Any]:
    return _service(request).preview_writeback(draft_id, payload)


@router.post("/drafts/{draft_id}/writeback")
def writeback(draft_id: str, payload: dict[str, Any], request: Request) -> dict[str, Any]:
    return _service(request).writeback(draft_id, payload)


def _require_loopback_request(request: Request) -> None:
    client = request.client
    try:
        is_loopback = client is not None and ipaddress.ip_address(client.host).is_loopback
    except ValueError:
        is_loopback = False
    if not is_loopback:
        raise WebApplicationError(
            "COMBAT_SKILLKIT_DIAGNOSTIC_LOCAL_ONLY",
            "诊断副本只能通过本机 Web Studio 管理。",
            status_code=403,
            stage="generation_diagnostics",
            retryable=False,
        )


__all__ = ["router"]
