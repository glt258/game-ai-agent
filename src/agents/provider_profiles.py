from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, replace
from enum import Enum
from types import MappingProxyType
from typing import Any, Literal, Mapping
from urllib.parse import urlparse

from .errors import ModelConfigurationError

DEEPSEEK_BASE_URL = "https://api.deepseek.com"
DEEPSEEK_OFFICIAL_PROVIDER_ID = "deepseek_official"
DEEPSEEK_OFFICIAL_MODEL_ID = "deepseek-flash"
DEEPSEEK_V4_PRO_MODEL_ID = "deepseek-v4-pro"
DEEPSEEK_STAGE_B_EXPERIMENT_OPERATION = "skill_generation_experiment"


class TransportFamily(str, Enum):
    OPENAI_CHAT_COMPLETIONS = "openai_chat_completions"
    OPENAI_RESPONSES = "openai_responses"
    ANTHROPIC_MESSAGES = "anthropic_messages"

    @classmethod
    def from_config(cls, value: str) -> "TransportFamily":
        normalized = value.strip().lower()
        aliases = {
            "chat_completions": cls.OPENAI_CHAT_COMPLETIONS,
            "openai_chat_completions": cls.OPENAI_CHAT_COMPLETIONS,
            "responses": cls.OPENAI_RESPONSES,
            "openai_responses": cls.OPENAI_RESPONSES,
            "messages": cls.ANTHROPIC_MESSAGES,
            "anthropic_messages": cls.ANTHROPIC_MESSAGES,
        }
        try:
            return aliases[normalized]
        except KeyError:
            supported = ", ".join(sorted(aliases))
            raise ModelConfigurationError(
                f"Unsupported NPC_LLM_TRANSPORT '{value}'. Supported values: {supported}"
            ) from None


class ThinkingModeBehavior(str, Enum):
    PROVIDER_DEFAULT = "provider_default"
    DISABLED = "disabled"


@dataclass(frozen=True)
class ProviderCapabilities:
    supports_tools: bool
    supports_json_schema: bool
    supports_json_object: bool
    supports_parallel_tool_calls: bool
    thinking_mode_behavior: ThinkingModeBehavior = (
        ThinkingModeBehavior.PROVIDER_DEFAULT
    )

    @property
    def supports_structured_output(self) -> bool:
        return self.supports_json_schema or self.supports_json_object


@dataclass(frozen=True)
class ProviderProfile:
    logical_provider: str
    default_base_url: str | None
    transport_family: TransportFamily
    capabilities: ProviderCapabilities
    provider_options: Mapping[str, Any]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "provider_options",
            MappingProxyType(deepcopy(dict(self.provider_options))),
        )


ProviderOperation = Literal[
    "character_generation",
    "character_structural_recovery",
    "character_repair",
    "skill_generation",
    "skill_generation_experiment",
    "skill_repair",
]

SUPPORTED_OPERATIONS = frozenset(
    {
        "character_generation",
        "character_structural_recovery",
        "character_repair",
        "skill_generation",
        DEEPSEEK_STAGE_B_EXPERIMENT_OPERATION,
        "skill_repair",
    }
)


@dataclass(frozen=True)
class ProviderRoute:
    """Trusted, secret-free route selected for one model operation."""

    operation: str
    provider_id: str
    model_id: str
    profile: ProviderProfile
    base_url: str | None = None
    source: str = "default"

    def __post_init__(self) -> None:
        operation = self.operation.strip()
        provider_id = self.provider_id.strip().lower()
        model_id = self.model_id.strip()
        if not operation or operation not in SUPPORTED_OPERATIONS:
            raise ModelConfigurationError(
                f"Unsupported provider operation '{self.operation}'. "
                f"Supported operations: {', '.join(sorted(SUPPORTED_OPERATIONS))}"
            )
        if not provider_id or provider_id != self.profile.logical_provider:
            raise ModelConfigurationError("Provider route identity does not match its profile")
        if not model_id:
            raise ModelConfigurationError("Provider route model_id must be non-empty")
        if not self.source.strip():
            raise ModelConfigurationError("Provider route source must be non-empty")
        if self.base_url is not None:
            parsed = urlparse(self.base_url)
            if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                raise ModelConfigurationError(
                    "Provider route base_url must be an absolute HTTP(S) URL"
                )
            if parsed.username or parsed.password:
                raise ModelConfigurationError(
                    "Provider route base_url must not contain credentials"
                )
        object.__setattr__(self, "operation", operation)
        object.__setattr__(self, "provider_id", provider_id)
        object.__setattr__(self, "model_id", model_id)
        if self.base_url is None:
            object.__setattr__(self, "base_url", self.profile.default_base_url)

    @property
    def provider(self) -> str:
        return self.provider_id

    @property
    def model(self) -> str:
        return self.model_id


CHAT_JSON_OBJECT_CAPABILITIES = ProviderCapabilities(
    supports_tools=True,
    supports_json_schema=False,
    supports_json_object=True,
    supports_parallel_tool_calls=False,
)

OPENAI_CAPABILITIES = ProviderCapabilities(
    # The direct profile remains model-agnostic. It uses conservative JSON
    # object mode rather than assuming every configured OpenAI model supports
    # strict Structured Outputs.
    supports_tools=True,
    supports_json_schema=False,
    supports_json_object=True,
    supports_parallel_tool_calls=True,
)

DEEPSEEK_CAPABILITIES = replace(
    CHAT_JSON_OBJECT_CAPABILITIES,
    thinking_mode_behavior=ThinkingModeBehavior.DISABLED,
)


PROVIDER_PROFILES: Mapping[str, ProviderProfile] = MappingProxyType(
    {
        "openai": ProviderProfile(
            "openai",
            None,
            TransportFamily.OPENAI_CHAT_COMPLETIONS,
            OPENAI_CAPABILITIES,
            {},
        ),
        "deepseek": ProviderProfile(
            "deepseek",
            DEEPSEEK_BASE_URL,
            TransportFamily.OPENAI_CHAT_COMPLETIONS,
            DEEPSEEK_CAPABILITIES,
            {"extra_body": {"thinking": {"type": "disabled"}}},
        ),
        # This runtime-only ID preserves the explicit official-route identity
        # for the skill operation while reusing the existing direct profile.
        DEEPSEEK_OFFICIAL_PROVIDER_ID: ProviderProfile(
            DEEPSEEK_OFFICIAL_PROVIDER_ID,
            DEEPSEEK_BASE_URL,
            TransportFamily.OPENAI_CHAT_COMPLETIONS,
            DEEPSEEK_CAPABILITIES,
            {"extra_body": {"thinking": {"type": "disabled"}}},
        ),
        "openai_compatible": ProviderProfile(
            "openai_compatible",
            None,
            TransportFamily.OPENAI_CHAT_COMPLETIONS,
            CHAT_JSON_OBJECT_CAPABILITIES,
            {},
        ),
    }
)


SUPPORTED_PROVIDERS = frozenset(PROVIDER_PROFILES)


def resolve_provider_profile(
    logical_provider: str,
    model: str,
    *,
    transport_override: str | None = None,
) -> ProviderProfile:
    provider = logical_provider.strip().lower()
    if provider not in SUPPORTED_PROVIDERS:
        supported = ", ".join(sorted(SUPPORTED_PROVIDERS))
        raise ModelConfigurationError(
            f"Unsupported NPC_LLM_PROVIDER '{provider}'. Supported providers: {supported}"
        )

    explicit_transport = (
        TransportFamily.from_config(transport_override)
        if transport_override is not None
        else None
    )
    profile = PROVIDER_PROFILES[provider]

    if explicit_transport is not None:
        profile = replace(profile, transport_family=explicit_transport)
    return profile


def apply_structured_output_override(
    profile: ProviderProfile,
    value: str | None,
) -> ProviderProfile:
    if value is None:
        return profile
    normalized = value.strip().lower()
    if normalized == "json_schema":
        capabilities = replace(
            profile.capabilities,
            supports_json_schema=True,
            supports_json_object=True,
        )
    elif normalized == "json_object":
        capabilities = replace(
            profile.capabilities,
            supports_json_schema=False,
            supports_json_object=True,
        )
    elif normalized == "none":
        capabilities = replace(
            profile.capabilities,
            supports_json_schema=False,
            supports_json_object=False,
        )
    else:
        raise ModelConfigurationError(
            f"Unsupported NPC_LLM_STRUCTURED_OUTPUT '{value}'. "
            "Supported values: json_schema, json_object, none"
        )
    return replace(profile, capabilities=capabilities)


__all__ = [
    "CHAT_JSON_OBJECT_CAPABILITIES",
    "DEEPSEEK_BASE_URL",
    "DEEPSEEK_OFFICIAL_MODEL_ID",
    "DEEPSEEK_OFFICIAL_PROVIDER_ID",
    "DEEPSEEK_STAGE_B_EXPERIMENT_OPERATION",
    "DEEPSEEK_V4_PRO_MODEL_ID",
    "PROVIDER_PROFILES",
    "ProviderCapabilities",
    "ProviderOperation",
    "ProviderProfile",
    "ProviderRoute",
    "SUPPORTED_OPERATIONS",
    "SUPPORTED_PROVIDERS",
    "ThinkingModeBehavior",
    "TransportFamily",
    "resolve_provider_profile",
    "apply_structured_output_override",
]
