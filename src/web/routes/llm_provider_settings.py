from __future__ import annotations

import ipaddress
from urllib.parse import urlparse

from fastapi import APIRouter, Request

from ..errors import WebApplicationError
from ..local_access import require_loopback_request
from ..schemas.llm_provider_settings import (
    LLMProviderConnectionTestRequestDTO,
    LLMProviderConnectionTestResponseDTO,
    LLMProviderSettingsResponseDTO,
    LLMProviderSettingsUpdateDTO,
    LLMSettingsCooldownResetRequestDTO,
)
from ..services.llm_provider_settings import (
    LLMProviderSettingsError,
    LLMProviderSettingsService,
)

router = APIRouter(prefix="/settings", tags=["settings"])


def _service(request: Request) -> LLMProviderSettingsService:
    return request.app.state.llm_provider_settings


def _require_local_browser_request(request: Request) -> None:
    try:
        require_loopback_request(request)
    except WebApplicationError as error:
        raise WebApplicationError(
            "LLM_SETTINGS_LOCAL_ONLY",
            "模型设置仅允许通过本机 Host 和本机连接访问。",
            status_code=403,
            stage="provider_settings",
            retryable=False,
            details={},
        ) from error

    origin = request.headers.get("origin")
    if origin is None:
        if request.method.upper() in {"POST", "PUT", "PATCH", "DELETE"}:
            raise WebApplicationError(
                "LLM_SETTINGS_ORIGIN_REQUIRED",
                "模型设置的状态变更请求必须携带本机 Studio Origin。",
                status_code=403,
                stage="provider_settings",
                retryable=False,
                details={},
            )
        return
    try:
        parsed = urlparse(origin)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError:
        hostname = None
        port = 0
    if (
        parsed.scheme.lower() not in {"http", "https"}
        or hostname is None
        or parsed.path not in {"", "/"}
        or parsed.query
        or parsed.fragment
        or parsed.username
        or parsed.password
        or "@" in parsed.netloc
        or port == 0
        or (
            hostname.lower() not in {"localhost", "127.0.0.1", "::1"}
            and not _is_loopback_address(hostname)
        )
    ):
        raise WebApplicationError(
            "LLM_SETTINGS_ORIGIN_REJECTED",
            "模型设置请求必须来自本机 Studio。",
            status_code=403,
            stage="provider_settings",
            retryable=False,
            details={},
        )


def _is_loopback_address(hostname: str) -> bool:
    try:
        return ipaddress.ip_address(hostname).is_loopback
    except ValueError:
        return False


def _raise_settings_error(error: LLMProviderSettingsError) -> None:
    raise WebApplicationError(
        error.code,
        error.message,
        status_code=error.status_code,
        stage="provider_settings",
        retryable=False,
        details={},
    ) from error


@router.get("/llm", response_model=LLMProviderSettingsResponseDTO)
def get_llm_provider_settings(request: Request) -> LLMProviderSettingsResponseDTO:
    _require_local_browser_request(request)
    try:
        return LLMProviderSettingsResponseDTO(**_service(request).snapshot())
    except LLMProviderSettingsError as error:
        _raise_settings_error(error)


@router.put("/llm", response_model=LLMProviderSettingsResponseDTO)
def save_llm_provider_settings(
    payload: LLMProviderSettingsUpdateDTO,
    request: Request,
) -> LLMProviderSettingsResponseDTO:
    _require_local_browser_request(request)
    try:
        snapshot = _service(request).save(
            provider=payload.provider,
            model=payload.model,
            base_url=payload.base_url,
            api_key=(
                payload.api_key.get_secret_value()
                if payload.api_key is not None
                else None
            ),
            clear_api_key=payload.clear_api_key,
            generation_mode=payload.generation_mode,
            fallback_enabled=payload.fallback_enabled,
            fallback_provider=payload.fallback_provider,
            fallback_model=payload.fallback_model,
            fallback_base_url=payload.fallback_base_url,
            fallback_api_key=(
                payload.fallback_api_key.get_secret_value()
                if payload.fallback_api_key is not None
                else None
            ),
            fallback_clear_api_key=payload.fallback_clear_api_key,
            fallback_generation_mode=payload.fallback_generation_mode,
            failover_mode=payload.failover_mode,
            failover_triggers=payload.failover_triggers,
            generation_timeout_mode=payload.generation_timeout_mode,
            generation_timeout_stage_seconds=payload.generation_timeout_stage_seconds,
            generation_timeout_total_seconds=payload.generation_timeout_total_seconds,
        )
        return LLMProviderSettingsResponseDTO(**snapshot)
    except LLMProviderSettingsError as error:
        _raise_settings_error(error)


@router.post(
    "/llm/cooldown/reset",
    response_model=LLMProviderSettingsResponseDTO,
)
def reset_llm_provider_cooldown(
    payload: LLMSettingsCooldownResetRequestDTO,
    request: Request,
) -> LLMProviderSettingsResponseDTO:
    _require_local_browser_request(request)
    try:
        return LLMProviderSettingsResponseDTO(
            **_service(request).reset_cooldown(route=payload.route)
        )
    except LLMProviderSettingsError as error:
        _raise_settings_error(error)


@router.post(
    "/llm/test",
    response_model=LLMProviderConnectionTestResponseDTO,
)
def test_llm_provider_connection(
    payload: LLMProviderConnectionTestRequestDTO,
    request: Request,
) -> LLMProviderConnectionTestResponseDTO:
    _require_local_browser_request(request)
    result = _service(request).test_connection(
        provider=payload.provider,
        model=payload.model,
        base_url=payload.base_url,
        api_key=(
            payload.api_key.get_secret_value() if payload.api_key is not None else None
        ),
        use_saved_fallback=payload.target == "fallback",
    )
    return LLMProviderConnectionTestResponseDTO(
        outcome=result.outcome,
        code=result.code,
        message=result.message,
        provider=result.provider,
        model=result.model,
        elapsed_ms=result.elapsed_ms,
        request_id=result.request_id,
        input_tokens=result.input_tokens,
        output_tokens=result.output_tokens,
        total_tokens=result.total_tokens,
    )


__all__ = ["router"]
