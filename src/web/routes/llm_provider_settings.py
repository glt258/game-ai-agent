from __future__ import annotations

import ipaddress
from urllib.parse import urlparse

from fastapi import APIRouter, Request

from ..errors import WebApplicationError
from ..schemas.llm_provider_settings import (
    LLMProviderConnectionTestRequestDTO,
    LLMProviderConnectionTestResponseDTO,
    LLMProviderSettingsResponseDTO,
    LLMProviderSettingsUpdateDTO,
)
from ..services.llm_provider_settings import (
    LLMProviderSettingsError,
    LLMProviderSettingsService,
)

router = APIRouter(prefix="/settings", tags=["settings"])


def _service(request: Request) -> LLMProviderSettingsService:
    return request.app.state.llm_provider_settings


def _require_local_browser_request(request: Request) -> None:
    client_host = request.client.host if request.client is not None else ""
    try:
        is_loopback = ipaddress.ip_address(client_host).is_loopback
    except ValueError:
        is_loopback = False
    if not is_loopback:
        raise WebApplicationError(
            "LLM_SETTINGS_LOCAL_ONLY",
            "模型设置仅允许从本机 Studio 访问。",
            status_code=403,
            stage="provider_settings",
            retryable=False,
            details={},
        )

    origin = request.headers.get("origin")
    if origin is None:
        return
    parsed = urlparse(origin)
    if (
        parsed.scheme not in {"http", "https"}
        or parsed.hostname is None
        or parsed.hostname.lower() not in {"localhost", "127.0.0.1", "::1"}
    ):
        raise WebApplicationError(
            "LLM_SETTINGS_ORIGIN_REJECTED",
            "模型设置请求必须来自本机 Studio。",
            status_code=403,
            stage="provider_settings",
            retryable=False,
            details={},
        )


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
        )
        return LLMProviderSettingsResponseDTO(**snapshot)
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
