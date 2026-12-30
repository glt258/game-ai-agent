from __future__ import annotations

from typing import Any, Literal

from pydantic import Field, SecretStr

from .common import WebModel

LLMProviderName = Literal["deepseek", "openai", "openai_compatible", "opencode_go"]
CharacterGenerationMode = Literal["fast", "balanced", "deep"]
FailoverMode = Literal["off", "auto", "confirm"]
GenerationTimeoutMode = Literal["default", "custom"]


class GenerationReasoningModeDTO(WebModel):
    stage: Literal["concept_search", "concept_selector", "planner", "generator"]
    label: str
    requested_effort: str
    effective_thinking_mode: str
    effective_reasoning_effort: str | None = None
    effective_max_output_tokens: int | None
    fallback_reason: str | None = None
    note: str


class LLMProviderOptionDTO(WebModel):
    id: LLMProviderName
    label: str
    requires_base_url: bool
    known_transport_models: list[str]
    supports_chat_completions: bool


class ProviderCooldownDTO(WebModel):
    trigger: str
    label: str
    remaining_seconds: float


class LLMProviderSettingsResponseDTO(WebModel):
    schema_version: Literal["web-llm-provider-settings/0.1"]
    configuration_source: Literal["user_settings", "environment", "unconfigured"]
    configuration_status: Literal[
        "ready", "missing_credentials", "needs_configuration", "invalid"
    ]
    # A saved retired provider may be shown as invalid so a user can replace it.
    provider: str | None
    model: str | None
    base_url: str | None
    api_key_configured: bool
    api_key_masked: str | None
    credential_source: Literal[
        "user_settings", "environment", "missing", "unavailable"
    ]
    error_code: str | None
    providers: list[LLMProviderOptionDTO]
    generation_mode: CharacterGenerationMode = "balanced"
    reasoning_modes: list[GenerationReasoningModeDTO] = Field(default_factory=list)
    fallback_enabled: bool = False
    fallback_provider: str | None = None
    fallback_model: str | None = None
    fallback_base_url: str | None = None
    fallback_api_key_configured: bool = False
    fallback_api_key_masked: str | None = None
    fallback_credential_source: Literal[
        "user_settings", "environment", "missing", "unavailable"
    ] = "missing"
    fallback_error_code: str | None = None
    fallback_generation_mode: CharacterGenerationMode = "balanced"
    fallback_reasoning_modes: list[GenerationReasoningModeDTO] = Field(default_factory=list)
    failover_mode: FailoverMode = "off"
    failover_triggers: dict[str, bool] = Field(default_factory=dict)
    failover_cost_notice: str = ""
    generation_timeout_mode: GenerationTimeoutMode = "default"
    generation_timeout_stage_seconds: dict[str, int] = Field(default_factory=dict)
    generation_timeout_total_seconds: int | None = None
    generation_timeout_defaults: dict[str, Any] = Field(default_factory=dict)
    generation_timeout_limits: dict[str, Any] = Field(default_factory=dict)
    generation_timeout_note: str = ""
    generation_timeout_overflow_note: str = ""
    generation_timeout_default_note: str = ""
    primary_cooldown: ProviderCooldownDTO | None = None
    fallback_cooldown: ProviderCooldownDTO | None = None


class LLMProviderSettingsUpdateDTO(WebModel):
    provider: LLMProviderName
    model: str = Field(min_length=1, max_length=200)
    base_url: str | None = Field(default=None, max_length=2048)
    api_key: SecretStr | None = Field(default=None, max_length=8192)
    clear_api_key: bool = False
    generation_mode: CharacterGenerationMode | None = None
    fallback_enabled: bool | None = None
    fallback_provider: LLMProviderName | None = None
    fallback_model: str | None = Field(default=None, max_length=200)
    fallback_base_url: str | None = Field(default=None, max_length=2048)
    fallback_api_key: SecretStr | None = Field(default=None, max_length=8192)
    fallback_clear_api_key: bool | None = None
    fallback_generation_mode: CharacterGenerationMode | None = None
    failover_mode: FailoverMode | None = None
    failover_triggers: dict[str, bool] | None = None
    generation_timeout_mode: GenerationTimeoutMode | None = None
    generation_timeout_stage_seconds: dict[str, int | None] | None = None
    generation_timeout_total_seconds: int | None = None


class LLMSettingsCooldownResetRequestDTO(WebModel):
    route: Literal["all", "primary", "fallback"] = "all"


class LLMProviderConnectionTestRequestDTO(WebModel):
    provider: LLMProviderName
    model: str = Field(min_length=1, max_length=200)
    base_url: str | None = Field(default=None, max_length=2048)
    api_key: SecretStr | None = Field(default=None, max_length=8192)
    target: Literal["primary", "fallback"] = "primary"


class LLMProviderConnectionTestResponseDTO(WebModel):
    outcome: Literal["SUCCEEDED", "FAILED"]
    code: str
    message: str
    provider: str
    model: str
    elapsed_ms: float
    request_id: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None


__all__ = [
    "CharacterGenerationMode",
    "FailoverMode",
    "GenerationReasoningModeDTO",
    "GenerationTimeoutMode",
    "LLMProviderConnectionTestRequestDTO",
    "LLMProviderConnectionTestResponseDTO",
    "LLMProviderName",
    "LLMProviderOptionDTO",
    "LLMProviderSettingsResponseDTO",
    "LLMProviderSettingsUpdateDTO",
    "LLMSettingsCooldownResetRequestDTO",
    "ProviderCooldownDTO",
]
