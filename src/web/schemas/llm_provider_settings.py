from __future__ import annotations

from typing import Literal

from pydantic import Field, SecretStr

from .common import WebModel

LLMProviderName = Literal["deepseek", "openai", "opencode_go", "openai_compatible"]


class LLMProviderOptionDTO(WebModel):
    id: LLMProviderName
    label: str
    requires_base_url: bool
    known_transport_models: list[str]
    supports_chat_completions: bool


class LLMProviderSettingsResponseDTO(WebModel):
    schema_version: Literal["web-llm-provider-settings/0.1"]
    configuration_source: Literal["user_settings", "environment", "unconfigured"]
    configuration_status: Literal[
        "ready", "missing_credentials", "needs_configuration", "invalid"
    ]
    provider: LLMProviderName | None
    model: str | None
    base_url: str | None
    api_key_configured: bool
    api_key_masked: str | None
    credential_source: Literal[
        "user_settings", "environment", "missing", "unavailable"
    ]
    error_code: str | None
    providers: list[LLMProviderOptionDTO]


class LLMProviderSettingsUpdateDTO(WebModel):
    provider: LLMProviderName
    model: str = Field(min_length=1, max_length=200)
    base_url: str | None = Field(default=None, max_length=2048)
    api_key: SecretStr | None = Field(default=None, max_length=8192)
    clear_api_key: bool = False


class LLMProviderConnectionTestRequestDTO(WebModel):
    provider: LLMProviderName
    model: str = Field(min_length=1, max_length=200)
    base_url: str | None = Field(default=None, max_length=2048)
    api_key: SecretStr | None = Field(default=None, max_length=8192)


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
    "LLMProviderConnectionTestRequestDTO",
    "LLMProviderConnectionTestResponseDTO",
    "LLMProviderName",
    "LLMProviderOptionDTO",
    "LLMProviderSettingsResponseDTO",
    "LLMProviderSettingsUpdateDTO",
]
