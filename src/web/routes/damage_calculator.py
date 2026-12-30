"""Read-only API for experimental damage calculations."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from ..errors import WebApplicationError
from ..local_access import require_loopback_request
from ..schemas.damage_calculator import (
    DamageCalculatorCompareRequestDTO,
    DamageCalculatorCompareResponseDTO,
    DamageCalculatorOptionsResponseDTO,
)

router = APIRouter(
    prefix="/calculator",
    tags=["damage-calculator"],
    dependencies=[Depends(require_loopback_request)],
)


def _calculator():
    """The source-checkout Studio owns the experimental formulas, outside the core wheel."""
    try:
        from ..services import damage_calculator
    except ModuleNotFoundError as error:
        if error.name not in {"experiments", "experiments.combat_balance_sim"}:
            raise
        raise WebApplicationError(
            "DAMAGE_CALCULATOR_UNAVAILABLE",
            "当前安装不包含实验伤害公式，请在完整 Studio 源码环境使用计算器。",
            status_code=503,
            stage="damage_calculator",
            retryable=False,
        ) from error
    return damage_calculator


@router.get("/options", response_model=DamageCalculatorOptionsResponseDTO)
def get_options(request: Request) -> DamageCalculatorOptionsResponseDTO:
    return _calculator().read_damage_calculator_options(request.app.state.canon)


@router.post("/compare", response_model=DamageCalculatorCompareResponseDTO)
def compare(payload: DamageCalculatorCompareRequestDTO) -> DamageCalculatorCompareResponseDTO:
    calculator = _calculator()
    try:
        return calculator.compare_damage_scenarios(payload)
    except calculator.DamageCalculatorInputError as error:
        raise WebApplicationError(
            "DAMAGE_CALCULATOR_INPUT_INVALID",
            f"当前实验参数无法计算：{error}。",
            status_code=422,
            stage="damage_calculator",
            retryable=False,
        ) from error
