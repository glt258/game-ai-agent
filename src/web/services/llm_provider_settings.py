"""Local, single-user storage and bounded connection checks for Web LLM settings."""

from __future__ import annotations

import base64
import csv
import ctypes
import ipaddress
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Protocol
from urllib.parse import urlparse, urlsplit

import httpx

from agents.character_generation_policy import (
    CHARACTER_GENERATION_MODES,
    DEFAULT_CHARACTER_GENERATION_MODE,
    character_generation_reasoning_plan,
)
from agents.character_generation_timeouts import (
    CharacterGenerationTimeoutError,
    GenerationTimeoutPolicy,
    default_generation_timeout_policy,
    generation_timeout_snapshot,
    normalize_generation_timeout_policy,
)
from agents.errors import ModelConfigurationError
from agents.model_factory import resolve_provider_route
from agents.models import safe_provider_metadata
from agents.provider_failover import (
    DEFAULT_FAILOVER_MODE,
    DEFAULT_FAILOVER_TRIGGERS,
    ProviderCooldownRegistry,
    failover_cost_notice,
    normalize_failover_mode,
    normalize_failover_triggers,
    route_identity_key,
)
from agents.provider_profiles import (
    DEEPSEEK_OFFICIAL_MODEL_ID,
    DEEPSEEK_OFFICIAL_PROVIDER_ID,
    DEEPSEEK_STAGE_B_EXPERIMENT_OPERATION,
    DEEPSEEK_V4_PRO_MODEL_ID,
    OPENCODE_GO_PROVIDER_ID,
    PROVIDER_PROFILES,
    SUPPORTED_PROVIDERS,
    ProviderRoute,
    TransportFamily,
    resolve_provider_profile,
)
from runtime_paths import resolve_app_data_directory

SETTINGS_SCHEMA_VERSION = 5
SETTINGS_FILE_NAME = "llm-provider-settings.json"
DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"
MAX_CONNECTION_RESPONSE_BYTES = 64 * 1024
CONNECTION_TIMEOUT_SECONDS = 12.0
_CREDENTIAL_REAUTH_MESSAGE = (
    "已保存的 API Key 未绑定到当前 Provider Origin。"
    "请为当前目标重新输入 API Key 并保存。"
)
# The official alias is a trusted operation route, not a generic Character
# Studio setting. Keep the existing public settings surface unchanged.
SUPPORTED_WEB_PROVIDERS = tuple(
    sorted(SUPPORTED_PROVIDERS - {DEEPSEEK_OFFICIAL_PROVIDER_ID})
)


class LLMProviderSettingsError(Exception):
    """A safe, user-facing configuration failure with no credential details."""

    def __init__(self, code: str, message: str, *, status_code: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


class SecretProtectionError(RuntimeError):
    """The operating system could not protect or recover a saved credential."""


class SecretProtector(Protocol):
    def protect(self, value: str) -> str: ...

    def unprotect(self, value: str) -> str: ...


class WindowsDPAPISecretProtector:
    """Protect local settings with the current Windows account's DPAPI key."""

    _ENTROPY = b"game-ai-agent-web-llm-provider-settings-v1"

    def protect(self, value: str) -> str:
        protected = self._crypt(value.encode("utf-8"), protect=True)
        return base64.b64encode(protected).decode("ascii")

    def unprotect(self, value: str) -> str:
        try:
            encrypted = base64.b64decode(value, validate=True)
            return self._crypt(encrypted, protect=False).decode("utf-8")
        except (ValueError, UnicodeDecodeError) as error:
            raise SecretProtectionError("Saved provider credential cannot be read") from error

    @staticmethod
    def _crypt(value: bytes, *, protect: bool) -> bytes:
        if sys.platform != "win32":
            raise SecretProtectionError(
                "Local provider credential storage requires a supported OS key store"
            )

        class DataBlob(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]

        crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        input_buffer = (ctypes.c_byte * len(value)).from_buffer_copy(value)
        entropy_buffer = (ctypes.c_byte * len(WindowsDPAPISecretProtector._ENTROPY)).from_buffer_copy(
            WindowsDPAPISecretProtector._ENTROPY
        )
        input_blob = DataBlob(len(value), ctypes.cast(input_buffer, ctypes.POINTER(ctypes.c_byte)))
        entropy_blob = DataBlob(
            len(WindowsDPAPISecretProtector._ENTROPY),
            ctypes.cast(entropy_buffer, ctypes.POINTER(ctypes.c_byte)),
        )
        output_blob = DataBlob()
        flags = 0x1  # CRYPTPROTECT_UI_FORBIDDEN

        if protect:
            function = crypt32.CryptProtectData
            function.argtypes = [
                ctypes.POINTER(DataBlob), wintypes.LPCWSTR, ctypes.POINTER(DataBlob),
                ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD,
                ctypes.POINTER(DataBlob),
            ]
            function.restype = wintypes.BOOL
            succeeded = function(
                ctypes.byref(input_blob), "Game AI Agent Web provider credential",
                ctypes.byref(entropy_blob), None, None, flags, ctypes.byref(output_blob),
            )
            description = None
        else:
            function = crypt32.CryptUnprotectData
            description = wintypes.LPWSTR()
            function.argtypes = [
                ctypes.POINTER(DataBlob), ctypes.POINTER(wintypes.LPWSTR),
                ctypes.POINTER(DataBlob), ctypes.c_void_p, ctypes.c_void_p,
                wintypes.DWORD, ctypes.POINTER(DataBlob),
            ]
            function.restype = wintypes.BOOL
            succeeded = function(
                ctypes.byref(input_blob), ctypes.byref(description),
                ctypes.byref(entropy_blob), None, None, flags, ctypes.byref(output_blob),
            )

        if not succeeded:
            raise SecretProtectionError("Windows could not protect the provider credential")
        try:
            return ctypes.string_at(output_blob.pbData, output_blob.cbData)
        finally:
            kernel32.LocalFree.argtypes = [ctypes.c_void_p]
            kernel32.LocalFree.restype = ctypes.c_void_p
            kernel32.LocalFree(output_blob.pbData)
            if description:
                kernel32.LocalFree(description)


def _normalize_generation_mode(value: object) -> str:
    if value is None:
        return DEFAULT_CHARACTER_GENERATION_MODE
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in CHARACTER_GENERATION_MODES:
            return normalized
    raise LLMProviderSettingsError(
        "LLM_GENERATION_MODE_INVALID",
        "生成模式必须是快速模式、均衡模式或深度模式。",
    )


@dataclass(frozen=True)
class StoredFallbackProviderSettings:
    provider: str
    model: str
    base_url: str | None
    encrypted_api_key: str | None = field(repr=False)
    credential_origin: str | None = None
    generation_mode: str = DEFAULT_CHARACTER_GENERATION_MODE
    enabled: bool = False


@dataclass(frozen=True)
class StoredLLMProviderSettings:
    provider: str
    model: str
    base_url: str | None
    encrypted_api_key: str | None = field(repr=False)
    credential_origin: str | None = None
    generation_mode: str = DEFAULT_CHARACTER_GENERATION_MODE
    fallback: StoredFallbackProviderSettings | None = None
    failover_mode: str = DEFAULT_FAILOVER_MODE
    failover_triggers: Mapping[str, bool] = field(
        default_factory=lambda: dict(DEFAULT_FAILOVER_TRIGGERS)
    )
    generation_timeout: GenerationTimeoutPolicy = field(
        default_factory=default_generation_timeout_policy
    )


@dataclass(frozen=True)
class ResolvedLiveProviderConfiguration:
    route: ProviderRoute
    api_key: str = field(repr=False)
    source: str
    generation_mode: str = DEFAULT_CHARACTER_GENERATION_MODE
    fallback_route: ProviderRoute | None = None
    fallback_api_key: str = field(default="", repr=False)
    fallback_generation_mode: str = DEFAULT_CHARACTER_GENERATION_MODE
    failover_mode: str = DEFAULT_FAILOVER_MODE
    failover_triggers: Mapping[str, bool] = field(
        default_factory=lambda: dict(DEFAULT_FAILOVER_TRIGGERS)
    )
    generation_timeout: GenerationTimeoutPolicy = field(
        default_factory=default_generation_timeout_policy
    )
    config_fingerprint: str | None = None

    @property
    def has_fallback(self) -> bool:
        return self.fallback_route is not None

    def __repr__(self) -> str:
        return (
            "ResolvedLiveProviderConfiguration("
            f"provider={self.route.provider_id!r}, model={self.route.model_id!r}, "
            f"source={self.source!r}, generation_mode={self.generation_mode!r}, "
            f"fallback_provider="
            f"{(self.fallback_route.provider_id if self.fallback_route else None)!r}, "
            f"fallback_model="
            f"{(self.fallback_route.model_id if self.fallback_route else None)!r}, "
            f"failover_mode={self.failover_mode!r}, "
            f"timeout_mode={self.generation_timeout.mode!r}, "
            "api_key='<redacted>', fallback_api_key='<redacted>')"
        )


@dataclass(frozen=True)
class ConnectionTestResult:
    outcome: str
    code: str
    message: str
    provider: str
    model: str
    elapsed_ms: float
    request_id: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None


def _validate_public_configuration(
    provider: str,
    model: str,
    base_url: str | None,
    *,
    source: str,
    operation: str = "character_generation",
) -> ProviderRoute:
    provider = provider.strip().lower()
    model = model.strip()
    if provider not in SUPPORTED_WEB_PROVIDERS:
        raise LLMProviderSettingsError(
            "LLM_PROVIDER_UNSUPPORTED", "请选择当前 Web 支持的服务商。"
        )
    if not model or len(model) > 200 or any(ord(char) < 32 for char in model):
        raise LLMProviderSettingsError(
            "LLM_MODEL_INVALID", "模型 ID 不能为空，且不能超过 200 个字符。"
        )

    try:
        profile = resolve_provider_profile(provider, model)
    except ModelConfigurationError as error:
        raise LLMProviderSettingsError(
            "LLM_PROVIDER_CONFIGURATION_INVALID",
            "当前服务商没有此模型对应的已支持传输配置。",
        ) from error
    if profile.transport_family is not TransportFamily.OPENAI_CHAT_COMPLETIONS:
        raise LLMProviderSettingsError(
            "LLM_PROVIDER_TRANSPORT_UNSUPPORTED",
            "当前 Web 生成链路只支持此服务商的 Chat Completions 模型。",
        )

    normalized_base_url = base_url.strip() if isinstance(base_url, str) else None
    normalized_base_url = normalized_base_url or profile.default_base_url
    if provider == "openai" and not normalized_base_url and source != "environment":
        normalized_base_url = DEFAULT_OPENAI_BASE_URL
    if provider == "openai_compatible" and not normalized_base_url:
        raise LLMProviderSettingsError(
            "LLM_BASE_URL_REQUIRED", "OpenAI Compatible 服务商必须填写 Base URL。"
        )
    if normalized_base_url:
        try:
            parsed = urlparse(normalized_base_url)
            hostname = parsed.hostname or ""
            port = parsed.port
        except ValueError as error:
            raise LLMProviderSettingsError(
                "LLM_BASE_URL_INVALID",
                "Base URL 主机或端口格式无效。",
            ) from error
        try:
            local_host = ipaddress.ip_address(hostname).is_loopback
        except ValueError:
            local_host = hostname.lower() == "localhost"
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.netloc
            or "@" in parsed.netloc
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
            or port == 0
            or (parsed.scheme == "http" and not local_host)
        ):
            raise LLMProviderSettingsError(
                "LLM_BASE_URL_INVALID",
                "Base URL 必须使用 HTTPS；仅本机回环地址可使用 HTTP，且不得包含凭据或查询参数。",
            )
    return ProviderRoute(
        operation=operation,
        provider_id=provider,
        model_id=model,
        profile=profile,
        base_url=normalized_base_url,
        source=source,
    )


def _normalized_origin(base_url: str | None) -> str:
    """Return the canonical scheme/host/port tuple used for credential binding."""

    if not base_url:
        raise LLMProviderSettingsError(
            "LLM_BASE_URL_INVALID", "服务商路由没有可绑定的目标 Origin。"
        )
    try:
        parsed = urlparse(base_url)
        scheme = parsed.scheme.lower()
        hostname = parsed.hostname
        port = parsed.port
    except ValueError as error:
        raise LLMProviderSettingsError(
            "LLM_BASE_URL_INVALID", "Base URL 主机或端口格式无效。"
        ) from error
    if scheme not in {"http", "https"} or not hostname or port == 0:
        raise LLMProviderSettingsError(
            "LLM_BASE_URL_INVALID", "Base URL 无法解析为有效 Origin。"
        )

    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        try:
            normalized_host = hostname.encode("idna").decode("ascii").lower()
        except UnicodeError as error:
            raise LLMProviderSettingsError(
                "LLM_BASE_URL_INVALID", "Base URL 主机名格式无效。"
            ) from error
    else:
        if isinstance(address, ipaddress.IPv6Address) and address.scope_id is not None:
            raise LLMProviderSettingsError(
                "LLM_BASE_URL_INVALID", "带接口范围的 IPv6 地址不能用作 Provider Origin。"
            )
        normalized_host = address.compressed.lower()

    effective_port = port if port is not None else (443 if scheme == "https" else 80)
    host_part = f"[{normalized_host}]" if ":" in normalized_host else normalized_host
    return f"{scheme}://{host_part}:{effective_port}"


def same_actual_route(first: ProviderRoute, second: ProviderRoute) -> bool:
    """Reject primary/fallback pairs resolving to the same provider/model/API root."""

    return (
        first.provider_id == second.provider_id
        and first.model_id == second.model_id
        and same_provider_endpoint(first, second)
    )


def same_provider_endpoint(first: ProviderRoute, second: ProviderRoute) -> bool:
    """Require the same provider and API root before sharing a key across stages."""

    if first.provider_id != second.provider_id:
        return False
    if not first.base_url or not second.base_url:
        # Only two implicit OpenAI routes use the very same SDK default.
        return first.provider_id == "openai" and first.base_url == second.base_url
    left, right = urlsplit(first.base_url), urlsplit(second.base_url)
    if left.query or left.fragment or right.query or right.fragment:
        return False
    # Different IDNA versions can fold distinct Unicode hosts to one ASCII name.
    # Never grant key reuse on the strength of that conversion alone.
    if left.hostname != right.hostname and not (left.netloc.isascii() and right.netloc.isascii()):
        return False
    # The same origin can serve different tenants under case-sensitive paths.
    return (
        _normalized_origin(first.base_url) == _normalized_origin(second.base_url)
        and left.path.rstrip("/") == right.path.rstrip("/")
    )


class LocalLLMProviderSettingsStore:
    """Persist non-secret settings beside an OS-protected credential blob."""

    def __init__(
        self,
        path: str | Path | None = None,
        *,
        protector: SecretProtector | None = None,
        secure_directory=None,
    ) -> None:
        self.path = (
            Path(path)
            if path is not None
            else resolve_app_data_directory() / "provider-settings" / SETTINGS_FILE_NAME
        )
        self.protector = protector or WindowsDPAPISecretProtector()
        self._secure_directory = secure_directory or _secure_windows_directory
        self._lock = threading.RLock()

    def load(self) -> StoredLLMProviderSettings | None:
        with self._lock:
            return self._load_unlocked()

    def save(
        self,
        *,
        provider: str,
        model: str,
        base_url: str | None,
        api_key: str | None,
        clear_api_key: bool,
        generation_mode: str | None = None,
        fallback_enabled: bool | None = None,
        fallback_provider: str | None = None,
        fallback_model: str | None = None,
        fallback_base_url: str | None = None,
        fallback_api_key: str | None = None,
        fallback_clear_api_key: bool | None = None,
        fallback_generation_mode: str | None = None,
        failover_mode: str | None = None,
        failover_triggers: Mapping[str, bool] | None = None,
        generation_timeout_mode: str | None = None,
        generation_timeout_stage_seconds: Mapping[str, int | None] | None = None,
        generation_timeout_total_seconds: int | None = None,
    ) -> StoredLLMProviderSettings:
        route = _validate_public_configuration(
            provider, model, base_url, source="user_settings"
        )
        normalized_key = self._normalize_secret(api_key, label="API Key")
        if clear_api_key and normalized_key is not None:
            raise LLMProviderSettingsError(
                "LLM_API_KEY_UPDATE_INVALID", "不能同时提交新 Key 和清除操作。"
            )
        requested_generation_mode = (
            _normalize_generation_mode(generation_mode)
            if generation_mode is not None
            else None
        )
        try:
            requested_failover_mode = (
                normalize_failover_mode(failover_mode)
                if failover_mode is not None
                else None
            )
            requested_failover_triggers = (
                normalize_failover_triggers(failover_triggers)
                if failover_triggers is not None
                else None
            )
        except ValueError as error:
            raise LLMProviderSettingsError(
                "LLM_FAILOVER_CONFIG_INVALID",
                "故障切换配置无效；模式必须是 OFF / AUTO / CONFIRM，触发项必须是布尔值。",
            ) from error
        requested_fallback_generation_mode = (
            _normalize_generation_mode(fallback_generation_mode)
            if fallback_generation_mode is not None
            else None
        )
        timeout_requested = any(
            value is not None
            for value in (
                generation_timeout_mode,
                generation_timeout_stage_seconds,
                generation_timeout_total_seconds,
            )
        )
        requested_generation_timeout: GenerationTimeoutPolicy | None = None
        if timeout_requested:
            try:
                requested_generation_timeout = normalize_generation_timeout_policy(
                    mode=(
                        generation_timeout_mode
                        or (
                            "custom"
                            if generation_timeout_total_seconds is not None
                            else "default"
                        )
                    ),
                    stage_seconds=generation_timeout_stage_seconds,
                    total_seconds=generation_timeout_total_seconds,
                )
            except CharacterGenerationTimeoutError as error:
                raise LLMProviderSettingsError(
                    "LLM_GENERATION_TIMEOUT_INVALID",
                    f"{error.message}（字段：{error.field}）",
                ) from error

        with self._lock:
            existing = self._load_unlocked()
            effective_generation_mode = (
                requested_generation_mode
                if requested_generation_mode is not None
                else (
                    existing.generation_mode
                    if existing is not None
                    else DEFAULT_CHARACTER_GENERATION_MODE
                )
            )
            credential_origin = _normalized_origin(route.base_url)
            if normalized_key is not None:
                protected_payload = json.dumps(
                    {
                        "provider": route.provider_id,
                        "origin": credential_origin,
                        "api_key": normalized_key,
                    },
                    ensure_ascii=True,
                    separators=(",", ":"),
                )
                try:
                    encrypted_api_key = self.protector.protect(protected_payload)
                except SecretProtectionError as error:
                    raise LLMProviderSettingsError(
                        "LLM_SECRET_STORAGE_UNAVAILABLE",
                        "当前系统无法安全保存 API Key。",
                        status_code=503,
                    ) from error
            elif clear_api_key:
                encrypted_api_key = None
                credential_origin = None
            elif (
                existing is not None
                and existing.provider == route.provider_id
                and existing.encrypted_api_key is not None
            ):
                if existing.credential_origin != credential_origin:
                    raise LLMProviderSettingsError(
                        "LLM_CREDENTIAL_REAUTH_REQUIRED",
                        "服务商或 API Origin 已变化，不能沿用已保存的 API Key。请为新目标重新输入 API Key 后保存。",
                        status_code=409,
                    )
                encrypted_api_key = existing.encrypted_api_key
                credential_origin = existing.credential_origin
            else:
                encrypted_api_key = None
                credential_origin = None

            existing_fallback = existing.fallback if existing is not None else None
            fallback_requested = any(
                value is not None
                for value in (
                    fallback_enabled,
                    fallback_provider,
                    fallback_model,
                    fallback_base_url,
                    fallback_api_key,
                    fallback_clear_api_key,
                    fallback_generation_mode,
                )
            )
            effective_fallback: StoredFallbackProviderSettings | None
            if fallback_requested:
                base = existing_fallback
                fb_provider = (
                    fallback_provider
                    if fallback_provider is not None
                    else (base.provider if base is not None else None)
                )
                fb_model = (
                    fallback_model
                    if fallback_model is not None
                    else (base.model if base is not None else None)
                )
                if fallback_provider is not None or fallback_model is not None:
                    fb_base_url = fallback_base_url
                else:
                    fb_base_url = (
                        fallback_base_url
                        if fallback_base_url is not None
                        else (base.base_url if base is not None else None)
                    )
                fb_enabled = (
                    fallback_enabled
                    if fallback_enabled is not None
                    else (base.enabled if base is not None else True)
                )
                fb_generation_mode = (
                    requested_fallback_generation_mode
                    if requested_fallback_generation_mode is not None
                    else (
                        base.generation_mode
                        if base is not None
                        else DEFAULT_CHARACTER_GENERATION_MODE
                    )
                )
                if fb_enabled and (not fb_provider or not fb_model):
                    raise LLMProviderSettingsError(
                        "LLM_FALLBACK_CONFIGURATION_REQUIRED",
                        "启用备用模型前必须填写备用服务商和备用模型 ID。",
                    )
                if fb_provider and fb_model:
                    fb_route = _validate_public_configuration(
                        fb_provider,
                        fb_model,
                        fb_base_url,
                        source="user_settings",
                    )
                    if same_actual_route(route, fb_route):
                        raise LLMProviderSettingsError(
                            "LLM_FALLBACK_ROUTE_IDENTICAL",
                            "主模型与备用模型不能解析到完全相同的实际路由；请更换模型或服务端点。",
                        )
                    normalized_fb_key = self._normalize_secret(
                        fallback_api_key, label="备用模型 API Key"
                    )
                    clear_fb = bool(fallback_clear_api_key)
                    if clear_fb and normalized_fb_key is not None:
                        raise LLMProviderSettingsError(
                            "LLM_API_KEY_UPDATE_INVALID",
                            "不能同时提交备用模型的新 Key 和清除操作。",
                        )
                    fb_origin = _normalized_origin(fb_route.base_url)
                    fb_encrypted, fb_origin_saved = self._resolve_saved_credential(
                        existing=base,
                        route=fb_route,
                        origin=fb_origin,
                        new_key=normalized_fb_key,
                        clear=clear_fb,
                        label="备用模型",
                    )
                    effective_fallback = StoredFallbackProviderSettings(
                        provider=fb_route.provider_id,
                        model=fb_route.model_id,
                        base_url=(
                            fb_base_url.strip()
                            if isinstance(fb_base_url, str) and fb_base_url.strip()
                            else None
                        ),
                        encrypted_api_key=fb_encrypted,
                        credential_origin=fb_origin_saved,
                        generation_mode=fb_generation_mode,
                        enabled=fb_enabled,
                    )
                else:
                    if fb_enabled:
                        raise LLMProviderSettingsError(
                            "LLM_FALLBACK_CONFIGURATION_REQUIRED",
                            "启用备用模型前必须填写备用服务商和备用模型 ID。",
                        )
                    effective_fallback = None
            else:
                effective_fallback = existing_fallback

            effective_failover_mode = (
                requested_failover_mode
                if requested_failover_mode is not None
                else (
                    existing.failover_mode
                    if existing is not None
                    else DEFAULT_FAILOVER_MODE
                )
            )
            effective_triggers = (
                requested_failover_triggers
                if requested_failover_triggers is not None
                else (
                    dict(existing.failover_triggers)
                    if existing is not None
                    else dict(DEFAULT_FAILOVER_TRIGGERS)
                )
            )
            if (
                effective_failover_mode != DEFAULT_FAILOVER_MODE
                and (effective_fallback is None or not effective_fallback.enabled)
            ):
                raise LLMProviderSettingsError(
                    "LLM_FALLBACK_REQUIRED",
                    "启用自动故障切换（AUTO / CONFIRM）前，请先启用并配置备用模型；OFF 模式不会切换。",
                )
            effective_generation_timeout = (
                requested_generation_timeout
                if requested_generation_timeout is not None
                else (
                    existing.generation_timeout
                    if existing is not None
                    else default_generation_timeout_policy()
                )
            )

            settings = StoredLLMProviderSettings(
                provider=route.provider_id,
                model=route.model_id,
                base_url=(base_url.strip() if isinstance(base_url, str) and base_url.strip() else None),
                encrypted_api_key=encrypted_api_key,
                credential_origin=credential_origin,
                generation_mode=effective_generation_mode,
                fallback=effective_fallback,
                failover_mode=effective_failover_mode,
                failover_triggers=effective_triggers,
                generation_timeout=effective_generation_timeout,
            )
            self._write_unlocked(settings)
            return settings

    @staticmethod
    def _normalize_secret(value: str | None, *, label: str) -> str | None:
        normalized = value.strip() if isinstance(value, str) else None
        if normalized is not None and not normalized:
            normalized = None
        if normalized is not None and (
            len(normalized) > 8192 or "\x00" in normalized
        ):
            raise LLMProviderSettingsError(
                "LLM_API_KEY_INVALID", f"{label}格式无效。"
            )
        return normalized

    def _resolve_saved_credential(
        self,
        *,
        existing: StoredFallbackProviderSettings | None,
        route: ProviderRoute,
        origin: str,
        new_key: str | None,
        clear: bool,
        label: str,
    ) -> tuple[str | None, str | None]:
        if new_key is not None:
            protected_payload = json.dumps(
                {
                    "provider": route.provider_id,
                    "origin": origin,
                    "api_key": new_key,
                },
                ensure_ascii=True,
                separators=(",", ":"),
            )
            try:
                return self.protector.protect(protected_payload), origin
            except SecretProtectionError as error:
                raise LLMProviderSettingsError(
                    "LLM_SECRET_STORAGE_UNAVAILABLE",
                    f"当前系统无法安全保存{label} API Key。",
                    status_code=503,
                ) from error
        if clear:
            return None, None
        if (
            existing is not None
            and existing.provider == route.provider_id
            and existing.encrypted_api_key is not None
        ):
            if existing.credential_origin != origin:
                raise LLMProviderSettingsError(
                    "LLM_CREDENTIAL_REAUTH_REQUIRED",
                    f"{label}服务商或 API Origin 已变化，不能沿用已保存的 API Key。请为{label}重新输入 API Key 后保存。",
                    status_code=409,
                )
            return existing.encrypted_api_key, existing.credential_origin
        return None, None

    def decrypt_api_key(self, settings: StoredLLMProviderSettings) -> str | None:
        return self._decrypt_bound_credential(
            encrypted=settings.encrypted_api_key,
            origin=settings.credential_origin,
            provider=settings.provider,
            label="API Key",
        )

    def decrypt_fallback_api_key(
        self, settings: StoredFallbackProviderSettings
    ) -> str | None:
        return self._decrypt_bound_credential(
            encrypted=settings.encrypted_api_key,
            origin=settings.credential_origin,
            provider=settings.provider,
            label="备用模型 API Key",
        )

    def _decrypt_bound_credential(
        self,
        *,
        encrypted: str | None,
        origin: str | None,
        provider: str,
        label: str,
    ) -> str | None:
        if encrypted is None or origin is None:
            return None
        try:
            protected_payload = self.protector.unprotect(encrypted)
        except SecretProtectionError as error:
            raise LLMProviderSettingsError(
                "LLM_SECRET_STORAGE_UNREADABLE",
                "已保存的 API Key 无法由当前 Windows 用户读取。",
                status_code=503,
            ) from error
        try:
            payload = json.loads(protected_payload)
        except (TypeError, json.JSONDecodeError) as error:
            raise LLMProviderSettingsError(
                "LLM_CREDENTIAL_BINDING_INVALID",
                "已保存的 API Key 无法验证目标绑定，请重新输入并保存。",
                status_code=503,
            ) from error
        if (
            not isinstance(payload, dict)
            or set(payload) != {"provider", "origin", "api_key"}
            or payload.get("provider") != provider
            or payload.get("origin") != origin
            or not isinstance(payload.get("api_key"), str)
            or not payload["api_key"]
        ):
            raise LLMProviderSettingsError(
                "LLM_CREDENTIAL_BINDING_INVALID",
                f"已保存的{label}无法验证目标绑定，请重新输入并保存。",
                status_code=503,
            )
        return payload["api_key"]

    def _load_unlocked(self) -> StoredLLMProviderSettings | None:
        if not self.path.exists():
            return None
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as error:
            raise LLMProviderSettingsError(
                "LLM_SETTINGS_UNREADABLE", "本地模型配置文件无法读取。", status_code=503
            ) from error
        legacy_expected = {
            "schema_version", "provider", "model", "base_url", "api_key_ciphertext"
        }
        version_2_expected = legacy_expected | {"credential_origin"}
        version_3_expected = version_2_expected | {"generation_mode"}
        version_4_expected = version_3_expected | {
            "fallback",
            "failover_mode",
            "failover_triggers",
        }
        current_expected = version_4_expected | {"generation_timeout"}
        if not isinstance(raw, dict):
            raise LLMProviderSettingsError(
                "LLM_SETTINGS_INVALID", "本地模型配置文件格式无效，请重新保存设置。", status_code=503
            )
        schema_version = raw.get("schema_version")
        generation_mode = DEFAULT_CHARACTER_GENERATION_MODE
        fallback: StoredFallbackProviderSettings | None = None
        failover_mode = DEFAULT_FAILOVER_MODE
        failover_triggers = dict(DEFAULT_FAILOVER_TRIGGERS)
        generation_timeout = default_generation_timeout_policy()
        if schema_version == 1 and set(raw) == legacy_expected:
            credential_origin = None
        elif schema_version == 2 and set(raw) == version_2_expected:
            credential_origin = raw.get("credential_origin")
        elif schema_version == 3 and set(raw) == version_3_expected:
            credential_origin = raw.get("credential_origin")
            try:
                generation_mode = _normalize_generation_mode(raw.get("generation_mode"))
            except LLMProviderSettingsError as error:
                raise LLMProviderSettingsError(
                    "LLM_SETTINGS_INVALID",
                    "本地模型配置文件格式无效，请重新保存设置。",
                    status_code=503,
                ) from error
        elif schema_version in {4, SETTINGS_SCHEMA_VERSION} and set(raw) == (
            version_4_expected if schema_version == 4 else current_expected
        ):
            credential_origin = raw.get("credential_origin")
            try:
                generation_mode = _normalize_generation_mode(raw.get("generation_mode"))
                failover_mode = normalize_failover_mode(raw.get("failover_mode"))
                failover_triggers = normalize_failover_triggers(
                    raw.get("failover_triggers")
                )
                raw_fallback = raw.get("fallback")
                if raw_fallback is not None:
                    fallback = self._parse_stored_fallback(raw_fallback)
                if schema_version == SETTINGS_SCHEMA_VERSION:
                    generation_timeout = GenerationTimeoutPolicy.from_mapping(
                        raw.get("generation_timeout")
                    )
            except (LLMProviderSettingsError, ValueError) as error:
                raise LLMProviderSettingsError(
                    "LLM_SETTINGS_INVALID",
                    "本地模型配置文件格式无效，请重新保存设置。",
                    status_code=503,
                ) from error
        else:
            raise LLMProviderSettingsError(
                "LLM_SETTINGS_INVALID", "本地模型配置文件格式无效，请重新保存设置。", status_code=503
            )
        provider, model, base_url, encrypted = (
            raw.get("provider"), raw.get("model"), raw.get("base_url"), raw.get("api_key_ciphertext")
        )
        if (
            not isinstance(provider, str)
            or not isinstance(model, str)
            or (base_url is not None and not isinstance(base_url, str))
            or (encrypted is not None and not isinstance(encrypted, str))
            or (credential_origin is not None and not isinstance(credential_origin, str))
        ):
            raise LLMProviderSettingsError(
                "LLM_SETTINGS_INVALID", "本地模型配置文件格式无效，请重新保存设置。", status_code=503
            )
        # Keep retired provider IDs readable so the settings UI can explain
        # that the saved route must be replaced. Live resolution validates the
        # route before obtaining or using its credential.
        return StoredLLMProviderSettings(
            provider,
            model,
            base_url,
            encrypted,
            credential_origin,
            generation_mode,
            fallback,
            failover_mode,
            failover_triggers,
            generation_timeout,
        )

    @staticmethod
    def _parse_stored_fallback(raw: Any) -> StoredFallbackProviderSettings:
        expected = {
            "enabled",
            "provider",
            "model",
            "base_url",
            "api_key_ciphertext",
            "credential_origin",
            "generation_mode",
        }
        if not isinstance(raw, dict) or set(raw) != expected:
            raise LLMProviderSettingsError(
                "LLM_SETTINGS_INVALID", "本地模型配置文件格式无效，请重新保存设置。", status_code=503
            )
        enabled = raw.get("enabled")
        provider = raw.get("provider")
        model = raw.get("model")
        base_url = raw.get("base_url")
        encrypted = raw.get("api_key_ciphertext")
        credential_origin = raw.get("credential_origin")
        if (
            not isinstance(enabled, bool)
            or not isinstance(provider, str)
            or not isinstance(model, str)
            or (base_url is not None and not isinstance(base_url, str))
            or (encrypted is not None and not isinstance(encrypted, str))
            or (credential_origin is not None and not isinstance(credential_origin, str))
        ):
            raise LLMProviderSettingsError(
                "LLM_SETTINGS_INVALID", "本地模型配置文件格式无效，请重新保存设置。", status_code=503
            )
        generation_mode = _normalize_generation_mode(raw.get("generation_mode"))
        return StoredFallbackProviderSettings(
            provider=provider,
            model=model,
            base_url=base_url,
            encrypted_api_key=encrypted,
            credential_origin=credential_origin,
            generation_mode=generation_mode,
            enabled=enabled,
        )

    def _write_unlocked(self, settings: StoredLLMProviderSettings) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._secure_directory(self.path.parent)
            fallback_document = None
            if settings.fallback is not None:
                fallback_document = {
                    "enabled": settings.fallback.enabled,
                    "provider": settings.fallback.provider,
                    "model": settings.fallback.model,
                    "base_url": settings.fallback.base_url,
                    "api_key_ciphertext": settings.fallback.encrypted_api_key,
                    "credential_origin": settings.fallback.credential_origin,
                    "generation_mode": settings.fallback.generation_mode,
                }
            document = {
                "schema_version": SETTINGS_SCHEMA_VERSION,
                "provider": settings.provider,
                "model": settings.model,
                "base_url": settings.base_url,
                "api_key_ciphertext": settings.encrypted_api_key,
                "credential_origin": settings.credential_origin,
                "generation_mode": settings.generation_mode,
                "fallback": fallback_document,
                "failover_mode": settings.failover_mode,
                "failover_triggers": dict(settings.failover_triggers),
                "generation_timeout": {
                    "mode": settings.generation_timeout.mode,
                    "stage_seconds": {
                        stage: settings.generation_timeout.stage_seconds[stage]
                        for stage in settings.generation_timeout.stage_seconds
                    },
                    "total_seconds": settings.generation_timeout.total_seconds,
                },
            }
            descriptor, temporary_name = tempfile.mkstemp(
                prefix=".llm-provider-settings-", suffix=".tmp", dir=self.path.parent
            )
            try:
                with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
                    json.dump(document, stream, ensure_ascii=False, separators=(",", ":"))
                    stream.flush()
                    os.fsync(stream.fileno())
                os.replace(temporary_name, self.path)
            except Exception:
                Path(temporary_name).unlink(missing_ok=True)
                raise
        except LLMProviderSettingsError:
            raise
        except (OSError, subprocess.SubprocessError) as error:
            raise LLMProviderSettingsError(
                "LLM_SECRET_STORAGE_UNAVAILABLE",
                "本地模型配置无法安全保存，请检查当前用户的数据目录权限。",
                status_code=503,
            ) from error


class LLMProviderSettingsService:
    """Resolve saved local settings before legacy environment-managed routing."""

    def __init__(
        self,
        store: LocalLLMProviderSettingsStore | None = None,
        *,
        environment: Mapping[str, str] | None = None,
        connection_tester: "ProviderConnectionTester | None" = None,
        cooldown_registry: ProviderCooldownRegistry | None = None,
    ) -> None:
        self.store = store or LocalLLMProviderSettingsStore()
        self.environment = os.environ if environment is None else environment
        self.connection_tester = connection_tester or ProviderConnectionTester()
        self.cooldown_registry = cooldown_registry or ProviderCooldownRegistry()

    def providers(self) -> list[dict[str, Any]]:
        labels = {
            "deepseek": "DeepSeek 官方 API",
            "openai": "OpenAI API",
            "openai_compatible": "OpenAI Compatible",
            OPENCODE_GO_PROVIDER_ID: "OpenCode Go（接入 Claude / GPT / Grok 等）",
        }
        providers: list[dict[str, Any]] = []
        for provider in SUPPORTED_WEB_PROVIDERS:
            profile = PROVIDER_PROFILES[provider]
            providers.append(
                {
                    "id": provider,
                    "label": labels[provider],
                    "requires_base_url": provider == "openai_compatible",
                    "known_transport_models": [],
                    "supports_chat_completions": profile.transport_family is TransportFamily.OPENAI_CHAT_COMPLETIONS,
                }
            )
        return providers

    def snapshot(self) -> dict[str, Any]:
        stored = self.store.load()
        if stored is not None:
            generation_mode = stored.generation_mode
            failover_mode = stored.failover_mode
            triggers = dict(stored.failover_triggers)
            timeout_fields = generation_timeout_snapshot(stored.generation_timeout)
            fallback_fields = self._fallback_snapshot_fields(stored.fallback, None)
            try:
                route = _validate_public_configuration(
                    stored.provider, stored.model, stored.base_url, source="user_settings"
                )
                saved_key = self._saved_api_key_for_route(stored, route)
                env_key = self._environment_key_for_route(route)
            except LLMProviderSettingsError as error:
                fallback_fields = self._fallback_snapshot_fields(stored.fallback, None)
                return self._snapshot(
                    source="user_settings",
                    status="invalid",
                    provider=stored.provider,
                    model=stored.model,
                    base_url=stored.base_url,
                    credential_source="unavailable",
                    configured=False,
                    error_code=error.code,
                    generation_mode=generation_mode,
                    failover_mode=failover_mode,
                    failover_triggers=triggers,
                    fallback_fields=fallback_fields,
                    timeout_fields=timeout_fields,
                )
            key_source = "user_settings" if saved_key else ("environment" if env_key else "missing")
            credential_error = (
                "LLM_CREDENTIAL_REAUTH_REQUIRED"
                if not saved_key
                and not env_key
                and self._stored_credential_needs_reentry(stored, route)
                else "LLM_API_KEY_MISSING"
            )
            fallback_fields = self._fallback_snapshot_fields(stored.fallback, route)
            return self._snapshot(
                source="user_settings",
                status="ready" if saved_key or env_key else "missing_credentials",
                provider=route.provider_id,
                model=route.model_id,
                base_url=route.base_url,
                credential_source=key_source,
                configured=bool(saved_key or env_key),
                error_code=None if saved_key or env_key else credential_error,
                generation_mode=generation_mode,
                reasoning_modes=character_generation_reasoning_plan(
                    route.profile,
                    route.model_id,
                    generation_mode,
                    base_url=route.base_url,
                ),
                failover_mode=failover_mode,
                failover_triggers=triggers,
                fallback_fields=fallback_fields,
                timeout_fields=timeout_fields,
                primary_cooldown=self._cooldown_fields(route),
                fallback_cooldown=(
                    self._cooldown_fields_from_fallback(stored.fallback)
                    if stored.fallback is not None and stored.fallback.enabled
                    else None
                ),
            )

        try:
            route = resolve_provider_route(
                "character_generation", environment=self.environment
            )
            _validate_public_configuration(
                route.provider_id,
                route.model_id,
                route.base_url,
                source="environment",
            )
            api_key = self._environment_key_for_provider(route.provider_id)
        except (ModelConfigurationError, LLMProviderSettingsError):
            configured = self._environment_route_configured()
            return self._snapshot(
                source="environment" if configured else "unconfigured",
                status="invalid" if configured else "needs_configuration",
                provider=None,
                model=None,
                base_url=None,
                credential_source="missing",
                configured=False,
                error_code=(
                    "LLM_PROVIDER_CONFIGURATION_INVALID"
                    if configured
                    else "LLM_PROVIDER_CONFIGURATION_MISSING"
                ),
            )
        return self._snapshot(
            source="environment",
            status="ready" if api_key else "missing_credentials",
            provider=route.provider_id,
            model=route.model_id,
            base_url=route.base_url,
            credential_source="environment" if api_key else "missing",
            configured=bool(api_key),
            error_code=None if api_key else "LLM_API_KEY_MISSING",
            reasoning_modes=character_generation_reasoning_plan(
                route.profile,
                route.model_id,
                DEFAULT_CHARACTER_GENERATION_MODE,
                base_url=route.base_url,
            ),
            timeout_fields=generation_timeout_snapshot(
                default_generation_timeout_policy()
            ),
            primary_cooldown=self._cooldown_fields(route),
        )

    def resolve_for_live(
        self,
        *,
        operation: str = "character_generation",
    ) -> ResolvedLiveProviderConfiguration:
        """Resolve one operation route using its existing trusted source."""

        stored = self.store.load()
        if operation == "skill_generation" and stored is None:
            return self._resolve_official_skill_generation()
        fallback_route: ProviderRoute | None = None
        fallback_api_key = ""
        fallback_generation_mode = DEFAULT_CHARACTER_GENERATION_MODE
        failover_mode = DEFAULT_FAILOVER_MODE
        failover_triggers = dict(DEFAULT_FAILOVER_TRIGGERS)
        generation_timeout = default_generation_timeout_policy()
        if stored is not None:
            route = _validate_public_configuration(
                stored.provider,
                stored.model,
                stored.base_url,
                source="user_settings",
                operation=operation,
            )
            api_key = self._saved_api_key_for_route(stored, route)
            if not api_key:
                api_key = self._environment_key_for_route(route)
            source = "user_settings"
            generation_mode = (
                stored.generation_mode
                if operation == "character_generation"
                else DEFAULT_CHARACTER_GENERATION_MODE
            )
            generation_timeout = (
                stored.generation_timeout
                if operation == "character_generation"
                else default_generation_timeout_policy()
            )
            failover_triggers = dict(stored.failover_triggers)
            if operation == "character_generation" and (
                stored.fallback is not None and stored.fallback.enabled
            ):
                fallback = stored.fallback
                fallback_route = _validate_public_configuration(
                    fallback.provider,
                    fallback.model,
                    fallback.base_url,
                    source="user_settings",
                    operation=operation,
                )
                if same_actual_route(route, fallback_route):
                    raise LLMProviderSettingsError(
                        "LLM_FALLBACK_ROUTE_IDENTICAL",
                        "主模型与备用模型不能解析到完全相同的实际路由；请更换模型或服务端点。",
                        status_code=503,
                    )
                fallback_api_key = (
                    self.store.decrypt_fallback_api_key(fallback) or ""
                )
                if not fallback_api_key:
                    raise LLMProviderSettingsError(
                        "LLM_API_KEY_MISSING",
                        "备用模型没有可用的 API Key，请在模型/API 设置页面为备用模型配置。",
                        status_code=503,
                    )
                fallback_generation_mode = fallback.generation_mode
                failover_mode = stored.failover_mode
        else:
            try:
                route = resolve_provider_route(
                    operation, environment=self.environment
                )
                api_key = self._environment_key_for_provider(route.provider_id)
            except ModelConfigurationError as error:
                configured = self._environment_route_configured()
                raise LLMProviderSettingsError(
                    (
                        "LLM_PROVIDER_CONFIGURATION_INVALID"
                        if configured
                        else "LLM_PROVIDER_CONFIGURATION_MISSING"
                    ),
                    (
                        "环境托管的服务商配置无效，请在模型/API 设置页面修正或保存本机配置。"
                        if configured
                        else "请先在模型/API 设置页面配置可用的服务商和模型。"
                    ),
                    status_code=503,
                ) from error
            source = "environment"
            generation_mode = DEFAULT_CHARACTER_GENERATION_MODE
        if not api_key:
            if stored is not None and self._stored_credential_needs_reentry(stored, route):
                raise LLMProviderSettingsError(
                    "LLM_CREDENTIAL_REAUTH_REQUIRED",
                    _CREDENTIAL_REAUTH_MESSAGE,
                    status_code=503,
                )
            raise LLMProviderSettingsError(
                "LLM_API_KEY_MISSING",
                "当前服务商没有可用的 API Key，请在模型/API 设置页面配置。",
                status_code=503,
            )
        return ResolvedLiveProviderConfiguration(
            route=route,
            api_key=api_key,
            source=source,
            generation_mode=generation_mode,
            fallback_route=fallback_route,
            fallback_api_key=fallback_api_key,
            fallback_generation_mode=fallback_generation_mode,
            failover_mode=failover_mode,
            failover_triggers=failover_triggers,
            generation_timeout=generation_timeout,
        )

    def _fallback_snapshot_fields(
        self,
        fallback: StoredFallbackProviderSettings | None,
        primary_route: ProviderRoute | None,
    ) -> dict[str, Any]:
        fields: dict[str, Any] = {
            "fallback_enabled": False,
            "fallback_provider": None,
            "fallback_model": None,
            "fallback_base_url": None,
            "fallback_api_key_configured": False,
            "fallback_api_key_masked": None,
            "fallback_credential_source": "missing",
            "fallback_error_code": None,
            "fallback_generation_mode": DEFAULT_CHARACTER_GENERATION_MODE,
            "fallback_reasoning_modes": [],
        }
        if fallback is None:
            return fields
        fields["fallback_enabled"] = fallback.enabled
        fields["fallback_provider"] = fallback.provider
        fields["fallback_model"] = fallback.model
        fields["fallback_base_url"] = fallback.base_url
        fields["fallback_generation_mode"] = fallback.generation_mode
        try:
            route = _validate_public_configuration(
                fallback.provider,
                fallback.model,
                fallback.base_url,
                source="user_settings",
            )
            if primary_route is not None and same_actual_route(primary_route, route):
                raise LLMProviderSettingsError(
                    "LLM_FALLBACK_ROUTE_IDENTICAL",
                    "主模型与备用模型不能解析到完全相同的实际路由；请更换模型或服务端点。",
                )
            configured = False
            credential_source = "missing"
            error_code: str | None = None
            if (
                fallback.provider == route.provider_id
                and fallback.credential_origin == _normalized_origin(route.base_url)
            ):
                try:
                    key = self.store.decrypt_fallback_api_key(fallback)
                    configured = bool(key)
                    credential_source = "user_settings" if key else "missing"
                except LLMProviderSettingsError as error:
                    credential_source = "unavailable"
                    error_code = error.code
            elif fallback.encrypted_api_key is not None:
                credential_source = "unavailable"
                error_code = "LLM_CREDENTIAL_REAUTH_REQUIRED"
            else:
                error_code = "LLM_API_KEY_MISSING"
            if not configured and error_code is None:
                error_code = "LLM_API_KEY_MISSING"
            fields.update(
                {
                    "fallback_provider": route.provider_id,
                    "fallback_model": route.model_id,
                    "fallback_base_url": route.base_url,
                    "fallback_api_key_configured": configured,
                    "fallback_api_key_masked": "••••••••" if configured else None,
                    "fallback_credential_source": credential_source,
                    "fallback_error_code": error_code if fallback.enabled else None,
                    "fallback_reasoning_modes": character_generation_reasoning_plan(
                        route.profile,
                        route.model_id,
                        fallback.generation_mode,
                        base_url=route.base_url,
                    ),
                }
            )
            return fields
        except LLMProviderSettingsError as error:
            fields["fallback_credential_source"] = "unavailable"
            fields["fallback_error_code"] = error.code
            return fields

    def _cooldown_fields(self, route: ProviderRoute) -> dict[str, Any] | None:
        snapshot = self.cooldown_registry.active(
            route_identity_key(
                provider=route.provider_id,
                model=route.model_id,
                base_url=route.base_url,
            )
        )
        return self._cooldown_to_dict(snapshot)

    def _cooldown_fields_from_fallback(
        self, fallback: StoredFallbackProviderSettings | None
    ) -> dict[str, Any] | None:
        if fallback is None:
            return None
        try:
            route = _validate_public_configuration(
                fallback.provider,
                fallback.model,
                fallback.base_url,
                source="user_settings",
            )
        except LLMProviderSettingsError:
            return None
        return self._cooldown_fields(route)

    @staticmethod
    def _cooldown_to_dict(snapshot: Any) -> dict[str, Any] | None:
        if snapshot is None:
            return None
        return {
            "trigger": snapshot.trigger,
            "label": snapshot.reason,
            "remaining_seconds": snapshot.remaining_seconds,
        }

    def resolve_for_skill_generation_experiment(
        self,
        model_id: str,
    ) -> ResolvedLiveProviderConfiguration:
        """Build the one allowlisted Pro route for an explicit Stage B experiment."""

        if model_id != DEEPSEEK_V4_PRO_MODEL_ID:
            raise LLMProviderSettingsError(
                "LLM_EXPERIMENT_MODEL_UNSUPPORTED",
                "Stage B 实验只允许使用已发现的 deepseek-v4-pro 模型。",
            )
        production = self._resolve_official_skill_generation()
        route = ProviderRoute(
            operation=DEEPSEEK_STAGE_B_EXPERIMENT_OPERATION,
            provider_id=production.route.provider_id,
            model_id=DEEPSEEK_V4_PRO_MODEL_ID,
            profile=production.route.profile,
            base_url=production.route.base_url,
            source="explicit_v6_stage_b_experiment",
        )
        return ResolvedLiveProviderConfiguration(
            route=route,
            api_key=production.api_key,
            source=production.source,
        )

    def _resolve_official_skill_generation(
        self,
    ) -> ResolvedLiveProviderConfiguration:
        """Resolve the Studio skill route without falling back to Character settings.

        WHY: the Combat Designer's approved production route is independent of
        the generic Character route. Its base URL, transport, and response
        capability come from the registered official provider profile rather
        than unrelated generic overrides.
        """

        prefix = "NPC_LLM_SKILL_GENERATION_"
        provider = self.environment.get(prefix + "PROVIDER", "").strip().lower()
        model = self.environment.get(prefix + "MODEL", "").strip()
        if not provider and not model:
            raise LLMProviderSettingsError(
                "LLM_PROVIDER_CONFIGURATION_MISSING",
                "技能生成专用 Provider 路由未配置；没有回退到通用路由。",
                status_code=503,
            )
        if not provider or not model:
            raise LLMProviderSettingsError(
                "LLM_PROVIDER_CONFIGURATION_INVALID",
                "技能生成 Provider 与模型必须成对配置；没有回退到通用路由。",
                status_code=503,
            )
        if (
            provider != DEEPSEEK_OFFICIAL_PROVIDER_ID
            or model != DEEPSEEK_OFFICIAL_MODEL_ID
        ):
            raise LLMProviderSettingsError(
                "LLM_PROVIDER_CONFIGURATION_INVALID",
                "技能生成路由必须使用已批准的 DeepSeek 官方 Provider 和模型。",
                status_code=503,
            )

        route_environment = dict(self.environment)
        for name in (
            "NPC_LLM_BASE_URL",
            "NPC_LLM_TRANSPORT",
            "NPC_LLM_STRUCTURED_OUTPUT",
        ):
            route_environment.pop(name, None)
        try:
            route = resolve_provider_route(
                "skill_generation",
                environment=route_environment,
            )
        except ModelConfigurationError as error:
            raise LLMProviderSettingsError(
                "LLM_PROVIDER_CONFIGURATION_INVALID",
                "技能生成的 DeepSeek 官方路由无效；没有回退到通用路由。",
                status_code=503,
            ) from error

        api_key = self._environment_key_for_provider(route.provider_id)
        if not api_key:
            raise LLMProviderSettingsError(
                "LLM_API_KEY_MISSING",
                "技能生成的 DeepSeek 官方 API Key 未配置；没有回退到通用密钥。",
                status_code=503,
            )
        return ResolvedLiveProviderConfiguration(
            route=route,
            api_key=api_key,
            source="environment",
        )

    def save(
        self,
        *,
        provider: str,
        model: str,
        base_url: str | None,
        api_key: str | None,
        clear_api_key: bool,
        generation_mode: str | None = None,
        fallback_enabled: bool | None = None,
        fallback_provider: str | None = None,
        fallback_model: str | None = None,
        fallback_base_url: str | None = None,
        fallback_api_key: str | None = None,
        fallback_clear_api_key: bool | None = None,
        fallback_generation_mode: str | None = None,
        failover_mode: str | None = None,
        failover_triggers: Mapping[str, bool] | None = None,
        generation_timeout_mode: str | None = None,
        generation_timeout_stage_seconds: Mapping[str, int | None] | None = None,
        generation_timeout_total_seconds: int | None = None,
    ) -> dict[str, Any]:
        self.store.save(
            provider=provider,
            model=model,
            base_url=base_url,
            api_key=api_key,
            clear_api_key=clear_api_key,
            generation_mode=generation_mode,
            fallback_enabled=fallback_enabled,
            fallback_provider=fallback_provider,
            fallback_model=fallback_model,
            fallback_base_url=fallback_base_url,
            fallback_api_key=fallback_api_key,
            fallback_clear_api_key=fallback_clear_api_key,
            fallback_generation_mode=fallback_generation_mode,
            failover_mode=failover_mode,
            failover_triggers=failover_triggers,
            generation_timeout_mode=generation_timeout_mode,
            generation_timeout_stage_seconds=generation_timeout_stage_seconds,
            generation_timeout_total_seconds=generation_timeout_total_seconds,
        )
        # A saved model/failover configuration change re-evaluates cooldowns.
        self.cooldown_registry.clear()
        return self.snapshot()

    def reset_cooldown(self, *, route: str = "all") -> dict[str, Any]:
        if route == "all":
            self.cooldown_registry.clear()
            return self.snapshot()
        stored = self.store.load()
        if stored is None:
            return self.snapshot()
        if route in {"primary", "fallback"}:
            try:
                routes = []
                if route == "primary":
                    routes.append(
                        _validate_public_configuration(
                            stored.provider, stored.model, stored.base_url, source="user_settings"
                        )
                    )
                elif stored.fallback is not None:
                    routes.append(
                        _validate_public_configuration(
                            stored.fallback.provider,
                            stored.fallback.model,
                            stored.fallback.base_url,
                            source="user_settings",
                        )
                    )
                for item in routes:
                    self.cooldown_registry.clear(
                        route_identity_key(
                            provider=item.provider_id,
                            model=item.model_id,
                            base_url=item.base_url,
                        )
                    )
            except LLMProviderSettingsError:
                pass
        return self.snapshot()

    def test_connection(
        self,
        *,
        provider: str,
        model: str,
        base_url: str | None,
        api_key: str | None,
        use_saved_fallback: bool = False,
    ) -> ConnectionTestResult:
        started = time.perf_counter()
        try:
            route = _validate_public_configuration(
                provider, model, base_url, source="connection_test"
            )
        except LLMProviderSettingsError as error:
            return ConnectionTestResult(
                "FAILED", error.code, error.message, provider, model,
                (time.perf_counter() - started) * 1000,
            )
        normalized_key = api_key.strip() if isinstance(api_key, str) else ""
        if not normalized_key:
            requires_reentry = False
            try:
                saved = self.store.load()
                if use_saved_fallback:
                    fallback = saved.fallback if saved is not None else None
                    if (
                        fallback is not None
                        and fallback.provider == route.provider_id
                        and fallback.credential_origin == _normalized_origin(route.base_url)
                    ):
                        normalized_key = self.store.decrypt_fallback_api_key(fallback) or ""
                    elif (
                        fallback is not None
                        and fallback.provider == route.provider_id
                        and fallback.encrypted_api_key is not None
                    ):
                        requires_reentry = True
                else:
                    if saved is not None and saved.provider == route.provider_id:
                        normalized_key = self._saved_api_key_for_route(saved, route) or ""
                        requires_reentry = self._stored_credential_needs_reentry(saved, route)
                    if not normalized_key:
                        normalized_key = self._environment_key_for_route(route)
            except LLMProviderSettingsError as error:
                return ConnectionTestResult(
                    "FAILED", error.code, error.message, route.provider_id, route.model_id,
                    (time.perf_counter() - started) * 1000,
                )
        if not normalized_key:
            if requires_reentry:
                return ConnectionTestResult(
                    "FAILED",
                    "LLM_CREDENTIAL_REAUTH_REQUIRED",
                    _CREDENTIAL_REAUTH_MESSAGE,
                    route.provider_id,
                    route.model_id,
                    (time.perf_counter() - started) * 1000,
                )
            return ConnectionTestResult(
                "FAILED",
                "LLM_API_KEY_MISSING",
                "请填写 API Key，或保存当前服务商的 API Key 后重试。",
                route.provider_id,
                route.model_id,
                (time.perf_counter() - started) * 1000,
            )
        return self.connection_tester.test(route, normalized_key)

    def _saved_api_key_for_route(
        self,
        stored: StoredLLMProviderSettings,
        route: ProviderRoute,
    ) -> str | None:
        if (
            stored.provider != route.provider_id
            or stored.credential_origin != _normalized_origin(route.base_url)
        ):
            return None
        return self.store.decrypt_api_key(stored)

    @staticmethod
    def _stored_credential_needs_reentry(
        stored: StoredLLMProviderSettings,
        route: ProviderRoute,
    ) -> bool:
        return (
            stored.provider == route.provider_id
            and stored.encrypted_api_key is not None
            and stored.credential_origin != _normalized_origin(route.base_url)
        )

    def _environment_key_for_route(self, route: ProviderRoute) -> str:
        """Use an environment credential only for its own configured route."""

        environment_route = None
        if self._environment_route_configured():
            try:
                environment_route = resolve_provider_route(
                    route.operation, environment=self.environment
                )
                environment_route = _validate_public_configuration(
                    environment_route.provider_id,
                    environment_route.model_id,
                    environment_route.base_url,
                    source="environment",
                    operation=route.operation,
                )
            except (ModelConfigurationError, LLMProviderSettingsError):
                # An explicitly configured but invalid route must fail closed.
                return ""
        if environment_route is not None:
            if (
                environment_route.provider_id == route.provider_id
                and _normalized_origin(environment_route.base_url)
                == _normalized_origin(route.base_url)
            ):
                return self._environment_key_for_provider(route.provider_id)

        # OPENAI_API_KEY and DEEPSEEK_API_KEY name a logical provider, so their
        # implicit target is only that profile's registered default Origin.
        # The generic NPC_LLM_API_KEY has no such provider/origin identity and
        # remains usable only through an exact environment-route match above.
        provider_key_name = {
            "openai": "OPENAI_API_KEY",
            "deepseek": "DEEPSEEK_API_KEY",
        }.get(route.provider_id)
        default_base_url = route.profile.default_base_url
        if provider_key_name and default_base_url:
            provider_key = self.environment.get(provider_key_name, "").strip()
            if (
                provider_key
                and _normalized_origin(default_base_url)
                == _normalized_origin(route.base_url)
            ):
                return provider_key
        return ""

    def _environment_key_for_provider(self, provider: str) -> str:
        if provider == DEEPSEEK_OFFICIAL_PROVIDER_ID:
            return self.environment.get("DEEPSEEK_API_KEY", "").strip()

        aliases = {
            "openai": ("OPENAI_API_KEY",),
            "deepseek": ("DEEPSEEK_API_KEY",),
        }
        for name in aliases.get(provider, ()):
            value = self.environment.get(name, "").strip()
            if value:
                return value
        try:
            env_route = resolve_provider_route(
                "character_generation", environment=self.environment
            )
        except ModelConfigurationError:
            return ""
        if env_route.provider_id != provider:
            return ""
        return self.environment.get("NPC_LLM_API_KEY", "").strip()

    def _environment_route_configured(self) -> bool:
        """Distinguish absent legacy configuration from a broken partial route."""

        names = (
            "NPC_LLM_PROVIDER",
            "NPC_LLM_MODEL",
            "NPC_LLM_BASE_URL",
            "NPC_LLM_TRANSPORT",
            "NPC_LLM_CHARACTER_GENERATION_PROVIDER",
            "NPC_LLM_CHARACTER_GENERATION_MODEL",
        )
        return any(self.environment.get(name, "").strip() for name in names)

    def _snapshot(
        self,
        *,
        source: str,
        status: str,
        provider: str | None,
        model: str | None,
        base_url: str | None,
        credential_source: str,
        configured: bool,
        error_code: str | None,
        generation_mode: str = DEFAULT_CHARACTER_GENERATION_MODE,
        reasoning_modes: list[dict[str, Any]] | None = None,
        failover_mode: str = DEFAULT_FAILOVER_MODE,
        failover_triggers: Mapping[str, bool] | None = None,
        fallback_fields: Mapping[str, Any] | None = None,
        timeout_fields: Mapping[str, Any] | None = None,
        primary_cooldown: Mapping[str, Any] | None = None,
        fallback_cooldown: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        fallback = {
            "fallback_enabled": False,
            "fallback_provider": None,
            "fallback_model": None,
            "fallback_base_url": None,
            "fallback_api_key_configured": False,
            "fallback_api_key_masked": None,
            "fallback_credential_source": "missing",
            "fallback_error_code": None,
            "fallback_generation_mode": DEFAULT_CHARACTER_GENERATION_MODE,
            "fallback_reasoning_modes": [],
        }
        if fallback_fields:
            fallback.update(dict(fallback_fields))
        return {
            "schema_version": "web-llm-provider-settings/0.1",
            "configuration_source": source,
            "configuration_status": status,
            "provider": provider,
            "model": model,
            "base_url": base_url,
            "api_key_configured": configured,
            "api_key_masked": "••••••••" if configured else None,
            "credential_source": credential_source,
            "error_code": error_code,
            "providers": self.providers(),
            "generation_mode": generation_mode,
            "reasoning_modes": list(reasoning_modes or []),
            **fallback,
            "failover_mode": failover_mode,
            "failover_triggers": dict(
                failover_triggers or DEFAULT_FAILOVER_TRIGGERS
            ),
            "failover_cost_notice": failover_cost_notice(),
            **(
                dict(timeout_fields)
                if timeout_fields is not None
                else generation_timeout_snapshot(default_generation_timeout_policy())
            ),
            "primary_cooldown": dict(primary_cooldown) if primary_cooldown else None,
            "fallback_cooldown": dict(fallback_cooldown) if fallback_cooldown else None,
        }


class ProviderConnectionTester:
    """Perform one no-retry Chat Completions request with a strict body limit."""

    def __init__(
        self,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout_seconds: float = CONNECTION_TIMEOUT_SECONDS,
        max_response_bytes: int = MAX_CONNECTION_RESPONSE_BYTES,
    ) -> None:
        self.transport = transport
        self.timeout_seconds = timeout_seconds
        self.max_response_bytes = max_response_bytes

    def test(self, route: ProviderRoute, api_key: str) -> ConnectionTestResult:
        started = time.perf_counter()
        base_url = route.base_url or DEFAULT_OPENAI_BASE_URL
        endpoint = f"{base_url.rstrip('/')}/chat/completions"
        payload: dict[str, Any] = {
            "model": route.model_id,
            "messages": [{"role": "user", "content": "Reply with OK."}],
            "max_tokens": 8,
            "temperature": 0,
            "stream": False,
        }
        extra_body = route.profile.provider_options.get("extra_body")
        if isinstance(extra_body, Mapping):
            payload.update(extra_body)

        # WHY: some gateways refuse to route before they ever look at the
        # credential, so a probe that omits the profile's routing headers would
        # report a misleading model/request failure. These headers come from the
        # trusted profile; the credential header stays owned by this method.
        request_headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        for name, value in route.profile.default_headers.items():
            if name.lower() == "authorization":
                continue
            request_headers[name] = value

        try:
            with httpx.Client(
                timeout=httpx.Timeout(self.timeout_seconds, connect=min(4.0, self.timeout_seconds)),
                follow_redirects=False,
                trust_env=False,
                transport=self.transport,
            ) as client:
                with client.stream(
                    "POST",
                    endpoint,
                    headers=request_headers,
                    json=payload,
                ) as response:
                    request_id = safe_provider_metadata(
                        response.headers.get("x-request-id")
                        or response.headers.get("request-id")
                        or response.headers.get("openai-request-id")
                    )
                    if response.status_code != 200:
                        return self._http_failure(
                            route, response.status_code, request_id, started
                        )
                    content_length = response.headers.get("content-length")
                    if content_length and content_length.isdecimal() and int(content_length) > self.max_response_bytes:
                        return self._failure(
                            route, "LLM_RESPONSE_TOO_LARGE", "服务商响应超过安全大小限制。",
                            started, request_id,
                        )
                    body = bytearray()
                    for chunk in response.iter_bytes():
                        body.extend(chunk)
                        if len(body) > self.max_response_bytes:
                            return self._failure(
                                route, "LLM_RESPONSE_TOO_LARGE", "服务商响应超过安全大小限制。",
                                started, request_id,
                            )
                    try:
                        parsed = json.loads(body)
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        return self._failure(
                            route, "LLM_RESPONSE_INVALID", "服务商返回了无法识别的响应。",
                            started, request_id,
                        )
                    if not isinstance(parsed, dict) or not isinstance(parsed.get("choices"), list) or not parsed["choices"]:
                        return self._failure(
                            route, "LLM_RESPONSE_INVALID", "服务商没有返回可用的模型响应。",
                            started, request_id,
                        )
                    usage = parsed.get("usage") if isinstance(parsed.get("usage"), dict) else {}
                    return ConnectionTestResult(
                        outcome="SUCCEEDED",
                        code="LLM_CONNECTION_SUCCEEDED",
                        message="连接成功；服务商已接受当前模型的测试请求。",
                        provider=route.provider_id,
                        model=route.model_id,
                        elapsed_ms=(time.perf_counter() - started) * 1000,
                        request_id=request_id,
                        input_tokens=_safe_token_count(usage.get("prompt_tokens")),
                        output_tokens=_safe_token_count(usage.get("completion_tokens")),
                        total_tokens=_safe_token_count(usage.get("total_tokens")),
                    )
        except httpx.TimeoutException:
            return self._failure(
                route, "LLM_CONNECTION_TIMEOUT", "连接测试超时，请检查网络或服务商状态。", started
            )
        except httpx.RequestError:
            return self._failure(
                route, "LLM_NETWORK_ERROR", "无法连接服务商，请检查 Base URL 和网络。", started
            )
        except Exception:
            return self._failure(
                route, "LLM_CONNECTION_FAILED", "连接测试未能完成，请检查配置后重试。", started
            )

    def _http_failure(
        self, route: ProviderRoute, status_code: int, request_id: str | None, started: float
    ) -> ConnectionTestResult:
        if status_code in {401, 403}:
            code, message = "LLM_AUTHENTICATION_FAILED", "认证失败，请检查 API Key。"
        elif status_code == 429:
            code, message = "LLM_RATE_LIMITED", "服务商暂时限流，请稍后重试。"
        elif status_code in {400, 404, 422}:
            code, message = "LLM_MODEL_OR_REQUEST_UNAVAILABLE", "服务商未接受当前模型或请求格式。"
        elif status_code >= 500:
            code, message = "LLM_PROVIDER_UNAVAILABLE", "服务商暂时不可用。"
        else:
            code, message = "LLM_REQUEST_REJECTED", "服务商拒绝了连接测试请求。"
        return self._failure(route, code, message, started, request_id)

    @staticmethod
    def _failure(
        route: ProviderRoute,
        code: str,
        message: str,
        started: float,
        request_id: str | None = None,
    ) -> ConnectionTestResult:
        return ConnectionTestResult(
            "FAILED", code, message, route.provider_id, route.model_id,
            (time.perf_counter() - started) * 1000, request_id,
        )


def _safe_token_count(value: Any) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 10**9:
        return value
    return None


def _secure_windows_directory(path: Path) -> None:
    """Restrict the dedicated settings directory to this user and system admins."""

    if sys.platform != "win32":
        raise OSError("Windows ACL protection is unavailable")
    identity = subprocess.run(
        ["whoami.exe", "/user", "/fo", "csv", "/nh"],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    ).stdout
    rows = list(csv.reader(identity.splitlines()))
    current_sid = rows[0][1] if rows and len(rows[0]) > 1 else ""
    if not re.fullmatch(r"S-1-(?:\d+-)*\d+", current_sid):
        raise OSError("Current Windows user identity is unavailable")
    subprocess.run(
        [
            "icacls.exe",
            str(path),
            "/inheritance:r",
            "/grant:r",
            f"*{current_sid}:(OI)(CI)F",
            "*S-1-5-18:(OI)(CI)F",
            "*S-1-5-32-544:(OI)(CI)F",
        ],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


__all__ = [
    "ConnectionTestResult",
    "LLMProviderSettingsError",
    "LLMProviderSettingsService",
    "LocalLLMProviderSettingsStore",
    "ProviderConnectionTester",
    "ResolvedLiveProviderConfiguration",
    "SUPPORTED_WEB_PROVIDERS",
    "WindowsDPAPISecretProtector",
    "same_provider_endpoint",
]
