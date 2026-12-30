from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any, Mapping
from urllib.parse import urlparse

from .character_generation import DeterministicCharacterGenerationModel
from .demo_model import DeterministicDemoModel
from .errors import ModelCapabilityError, ModelConfigurationError
from .live_llm import LiveLLMAdapter
from .model_protocol import AgentModel
from .openai_provider import OpenAIChatClient
from .provider_profiles import (
    DEEPSEEK_OFFICIAL_MODEL_ID,
    DEEPSEEK_OFFICIAL_PROVIDER_ID,
    DEEPSEEK_STAGE_B_EXPERIMENT_OPERATION,
    DEEPSEEK_V4_PRO_MODEL_ID,
    SUPPORTED_OPERATIONS,
    ProviderProfile,
    ProviderRoute,
    TransportFamily,
    apply_structured_output_override,
    resolve_provider_profile,
)
from .provider_protocol import ProviderChatClient


@dataclass(frozen=True)
class LiveLLMSettings:
    provider: str
    model: str
    api_key: str
    base_url: str | None
    timeout_seconds: float
    max_retries: int
    profile: ProviderProfile
    operation: str = "character_generation"
    route_source: str = "environment"

    @property
    def transport(self) -> TransportFamily:
        return self.profile.transport_family

    @property
    def route(self) -> ProviderRoute:
        return ProviderRoute(
            operation=self.operation,
            provider_id=self.provider,
            model_id=self.model,
            profile=self.profile,
            base_url=self.base_url,
            source=self.route_source,
        )

    def __repr__(self) -> str:
        return (
            "LiveLLMSettings("
            f"provider={self.provider!r}, model={self.model!r}, "
            "api_key='<redacted>', "
            f"base_url={self.base_url!r}, timeout_seconds={self.timeout_seconds!r}, "
            f"max_retries={self.max_retries!r}, profile={self.profile!r}, "
            f"operation={self.operation!r})"
        )

    @classmethod
    def from_environment(
        cls,
        environment: Mapping[str, str] | None = None,
        *,
        operation: str = "character_generation",
        runtime_route: ProviderRoute | Mapping[str, str] | tuple[str, str] | None = None,
        operation_routes: Mapping[str, ProviderRoute | Mapping[str, str] | tuple[str, str]]
        | None = None,
        api_key_override: str | None = None,
    ) -> "LiveLLMSettings":
        values = os.environ if environment is None else environment
        route = resolve_provider_route(
            operation,
            environment=values,
            runtime_override=runtime_route,
            operation_overrides=operation_routes,
        )
        provider = route.provider_id
        model = route.model_id
        api_key = (
            api_key_override.strip()
            if api_key_override is not None
            else _provider_api_key(values, provider, route_source=route.source)
        )
        if not api_key:
            raise ModelConfigurationError(
                "Live model selected but no API key is configured for provider "
                f"'{provider}' (NPC_LLM_API_KEY fallback)"
            )
        explicit_base_url = (
            route.base_url
            if isinstance(runtime_route, ProviderRoute)
            else values.get("NPC_LLM_BASE_URL", "").strip() or None
        )
        profile = route.profile
        structured_output_override = (
            values.get("NPC_LLM_STRUCTURED_OUTPUT", "").strip() or None
        )
        profile = apply_structured_output_override(
            profile,
            structured_output_override,
        )
        base_url = explicit_base_url or route.base_url
        if provider == "openai_compatible" and base_url is None:
            raise ModelConfigurationError(
                "NPC_LLM_BASE_URL is required for provider 'openai_compatible'"
            )
        _validate_base_url(base_url)
        timeout = cls._float(values, "NPC_LLM_TIMEOUT_SECONDS", 30.0)
        if not 1 <= timeout <= 300:
            raise ModelConfigurationError(
                "NPC_LLM_TIMEOUT_SECONDS must be from 1 to 300"
            )
        retries = cls._integer(values, "NPC_LLM_MAX_RETRIES", 2)
        if not 0 <= retries <= 3:
            raise ModelConfigurationError("NPC_LLM_MAX_RETRIES must be from 0 to 3")
        return cls(
            provider,
            model,
            api_key,
            base_url,
            timeout,
            retries,
            profile,
            operation,
            route.source,
        )

    @staticmethod
    def _float(values: Mapping[str, str], name: str, default: float) -> float:
        raw = values.get(name, str(default)).strip()
        try:
            return float(raw)
        except ValueError:
            raise ModelConfigurationError(f"{name} must be a number") from None

    @staticmethod
    def _integer(values: Mapping[str, str], name: str, default: int) -> int:
        raw = values.get(name, str(default)).strip()
        try:
            return int(raw)
        except ValueError:
            raise ModelConfigurationError(f"{name} must be an integer") from None


def _validate_base_url(base_url: str | None) -> None:
    if base_url is None:
        return
    parsed = urlparse(base_url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ModelConfigurationError(
            "NPC_LLM_BASE_URL must be an absolute HTTP(S) URL"
        )
    if parsed.username or parsed.password:
        raise ModelConfigurationError("NPC_LLM_BASE_URL must not contain credentials")


def _provider_api_key(
    values: Mapping[str, str],
    provider: str,
    *,
    route_source: str = "environment",
) -> str:
    """Resolve provider-specific environment credentials before the legacy key."""

    if provider == DEEPSEEK_OFFICIAL_PROVIDER_ID:
        # WHY: the official route must never borrow the generic key that may
        # belong to an unrelated gateway.
        return values.get("DEEPSEEK_API_KEY", "").strip()

    aliases = {
        "openai": ("OPENAI_API_KEY",),
        "deepseek": ("DEEPSEEK_API_KEY",),
    }
    for name in aliases.get(provider, ()):
        value = values.get(name, "").strip()
        if value:
            return value

    # The generic key has no provider identity. It may only fund a route whose
    # provider is the environment-managed route (or an explicit matching stage
    # route whose provider matches the environment provider); never borrow it
    # across providers.
    generic = values.get("NPC_LLM_API_KEY", "").strip()
    if not generic:
        return ""
    if route_source in {"environment", "operation_override"}:
        return generic
    candidate_providers = {
        values.get("NPC_LLM_PROVIDER", "openai").strip().lower(),
        values.get("NPC_LLM_CHARACTER_GENERATION_PROVIDER", "").strip().lower(),
    }
    if provider in candidate_providers:
        return generic
    return ""


def _route_pair(value: Any, *, operation: str, source: str) -> tuple[str, str]:
    if isinstance(value, ProviderRoute):
        if value.operation != operation:
            raise ModelConfigurationError(
                f"Provider route operation mismatch: expected '{operation}'"
            )
        return value.provider_id, value.model_id
    if isinstance(value, Mapping):
        provider = value.get("provider_id", value.get("provider"))
        model = value.get("model_id", value.get("model"))
    elif isinstance(value, (tuple, list)) and len(value) == 2:
        provider, model = value
    else:
        raise ModelConfigurationError(
            f"{source} for operation '{operation}' must provide provider and model"
        )
    if not isinstance(provider, str) or not isinstance(model, str):
        raise ModelConfigurationError(
            f"{source} for operation '{operation}' must provide provider and model"
        )
    provider = provider.strip().lower()
    model = model.strip()
    if not provider or not model:
        raise ModelConfigurationError(
            f"{source} for operation '{operation}' must provide provider and model"
        )
    return provider, model


def _validate_route_scope(operation: str, provider: str, model: str) -> None:
    """Keep the explicit official route limited to its approved skill role."""

    if provider != DEEPSEEK_OFFICIAL_PROVIDER_ID:
        return
    if (operation, model) in {
        ("skill_generation", DEEPSEEK_OFFICIAL_MODEL_ID),
        (DEEPSEEK_STAGE_B_EXPERIMENT_OPERATION, DEEPSEEK_V4_PRO_MODEL_ID),
    }:
        return
    raise ModelConfigurationError(
        "deepseek_official route is restricted to the approved operations: "
        "Flash for normal skill generation and V4 Pro only for the explicit "
        "Stage B experiment operation"
    )


def resolve_provider_route(
    operation: str,
    *,
    environment: Mapping[str, str] | None = None,
    runtime_override: ProviderRoute | Mapping[str, str] | tuple[str, str] | None = None,
    operation_overrides: Mapping[str, ProviderRoute | Mapping[str, str] | tuple[str, str]]
    | None = None,
) -> ProviderRoute:
    """Resolve one trusted, secret-free route for a live operation."""

    operation = operation.strip()
    if operation not in SUPPORTED_OPERATIONS:
        raise ModelConfigurationError(
            f"Unsupported provider operation '{operation}'. Supported operations: "
            f"{', '.join(sorted(SUPPORTED_OPERATIONS))}"
        )
    if isinstance(runtime_override, ProviderRoute):
        if runtime_override.operation != operation:
            raise ModelConfigurationError(
                f"Provider route operation mismatch: expected '{operation}'"
            )
        _validate_route_scope(
            operation, runtime_override.provider_id, runtime_override.model_id
        )
        return runtime_override
    values = os.environ if environment is None else environment
    source = "environment"
    if runtime_override is not None:
        provider, model = _route_pair(
            runtime_override, operation=operation, source="runtime_override"
        )
        source = "runtime_override"
    else:
        configured = operation_overrides.get(operation) if operation_overrides else None
        if configured is not None:
            provider, model = _route_pair(
                configured, operation=operation, source="operation_overrides"
            )
            source = "operation_override"
        else:
            prefix = f"NPC_LLM_{operation.upper()}_"
            op_provider = values.get(prefix + "PROVIDER", "").strip()
            op_model = values.get(prefix + "MODEL", "").strip()
            if bool(op_provider) != bool(op_model):
                raise ModelConfigurationError(
                    f"{prefix}PROVIDER and {prefix}MODEL must be configured together"
                )
            if op_provider and op_model:
                provider, model = op_provider.lower(), op_model
                source = "operation_override"
            else:
                provider = values.get("NPC_LLM_PROVIDER", "openai").strip().lower()
                model = values.get("NPC_LLM_MODEL", "").strip()
                if not model:
                    raise ModelConfigurationError(
                        "Live model selected but NPC_LLM_MODEL is not configured"
                    )
    _validate_route_scope(operation, provider, model)
    transport_override = values.get("NPC_LLM_TRANSPORT", "").strip() or None
    profile = resolve_provider_profile(
        provider,
        model,
        transport_override=transport_override,
    )
    profile = apply_structured_output_override(
        profile,
        values.get("NPC_LLM_STRUCTURED_OUTPUT", "").strip() or None,
    )
    explicit_base_url = values.get("NPC_LLM_BASE_URL", "").strip() or None
    base_url = explicit_base_url or profile.default_base_url
    if provider == "openai_compatible" and base_url is None:
        raise ModelConfigurationError(
            "NPC_LLM_BASE_URL is required for provider 'openai_compatible'"
        )
    _validate_base_url(base_url)
    return ProviderRoute(
        operation=operation,
        provider_id=provider,
        model_id=model,
        profile=profile,
        base_url=base_url,
        source=source,
    )


def model_from_environment(
    environment: Mapping[str, str] | None = None,
    *,
    mode_override: str | None = None,
    client: ProviderChatClient | None = None,
    operation: str = "character_generation",
    runtime_route: ProviderRoute | Mapping[str, str] | tuple[str, str] | None = None,
    operation_routes: Mapping[str, ProviderRoute | Mapping[str, str] | tuple[str, str]]
    | None = None,
    api_key_override: str | None = None,
) -> AgentModel:
    values = os.environ if environment is None else environment
    mode = (mode_override or values.get("NPC_AGENT_MODEL", "offline")).strip().lower()
    if mode == "offline":
        return DeterministicDemoModel()
    if mode != "live":
        raise ModelConfigurationError(
            f"Unsupported NPC_AGENT_MODEL '{mode}'. Supported modes: offline, live"
        )
    settings = LiveLLMSettings.from_environment(
        values,
        operation=operation,
        runtime_route=runtime_route,
        operation_routes=operation_routes,
        api_key_override=api_key_override,
    )
    _ensure_transport_implemented(settings.profile)
    provider_client = client
    if provider_client is None:
        provider_client = OpenAIChatClient(
            api_key=settings.api_key,
            provider=settings.provider,
            base_url=settings.base_url,
            timeout_seconds=settings.timeout_seconds,
            request_options=settings.profile.provider_options,
            default_headers=settings.profile.default_headers,
        )
    return LiveLLMAdapter(
        provider_client,
        provider=settings.provider,
        model=settings.model,
        profile=settings.profile,
        route=settings.route,
        timeout_seconds=settings.timeout_seconds,
        max_retries=settings.max_retries,
    )


def character_model_from_environment(
    environment: Mapping[str, str] | None = None,
    *,
    mode_override: str | None = None,
    client: ProviderChatClient | None = None,
    operation: str = "character_generation",
    runtime_route: ProviderRoute | Mapping[str, str] | tuple[str, str] | None = None,
    operation_routes: Mapping[str, ProviderRoute | Mapping[str, str] | tuple[str, str]]
    | None = None,
    api_key_override: str | None = None,
) -> AgentModel:
    """Build the same provider-neutral model boundary for authoring.

    Configuration remains backward-compatible with the existing NPC_* names;
    only the offline fixture differs by agent consumer.
    """
    values = os.environ if environment is None else environment
    mode = (mode_override or values.get("NPC_AGENT_MODEL", "offline")).strip().lower()
    if mode == "offline":
        return DeterministicCharacterGenerationModel()
    if mode != "live":
        raise ModelConfigurationError(
            f"Unsupported NPC_AGENT_MODEL '{mode}'. Supported modes: offline, live"
        )
    settings = LiveLLMSettings.from_environment(
        values,
        operation=operation,
        runtime_route=runtime_route,
        operation_routes=operation_routes,
        api_key_override=api_key_override,
    )
    _ensure_transport_implemented(settings.profile)
    provider_client = client
    if provider_client is None:
        provider_client = OpenAIChatClient(
            api_key=settings.api_key,
            provider=settings.provider,
            base_url=settings.base_url,
            timeout_seconds=settings.timeout_seconds,
            request_options=settings.profile.provider_options,
            default_headers=settings.profile.default_headers,
        )
    return LiveLLMAdapter(
        provider_client,
        provider=settings.provider,
        model=settings.model,
        profile=settings.profile,
        route=settings.route,
        timeout_seconds=settings.timeout_seconds,
        max_retries=settings.max_retries,
    )


def _ensure_transport_implemented(profile: ProviderProfile) -> None:
    if profile.transport_family is not TransportFamily.OPENAI_CHAT_COMPLETIONS:
        raise ModelCapabilityError(
            f"Transport '{profile.transport_family.value}' is recognized but not implemented"
        )


__all__ = [
    "LiveLLMSettings",
    "character_model_from_environment",
    "model_from_environment",
    "resolve_provider_route",
]
