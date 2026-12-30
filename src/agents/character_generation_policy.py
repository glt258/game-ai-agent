"""Stage-level reasoning and output-budget policy for Character Generation V2.

Model selection is intentionally separate from reasoning intensity. The four
Character V2 stages always use the same resolved Provider/model route, while
this module decides which provider-supported controls and per-stage output
budgets are sent for the selected generation mode.

Capability rules stay conservative:

* DeepSeek direct profiles support a thinking on/off switch for known models,
  but no bounded reasoning-effort parameter is invented.
* OpenAI supports ``reasoning_effort`` only for model families that declare it.
* OpenCode Go and unknown gateways receive no undocumented reasoning fields;
  their effective mode remains provider default and is reported honestly.
* Temperature is never combined with an explicit reasoning control.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Literal, Mapping
from urllib.parse import urlsplit

from .provider_profiles import (
    DEEPSEEK_BASE_URL,
    DEEPSEEK_OFFICIAL_PROVIDER_ID,
    DEEPSEEK_V4_FLASH_MODEL_ID,
    DEEPSEEK_V4_PRO_MODEL_ID,
    OPENCODE_GO_BASE_URL,
    OPENCODE_GO_PROVIDER_ID,
    ProviderProfile,
    TransportFamily,
)

CharacterGenerationMode = Literal["fast", "balanced", "deep"]
CharacterGenerationStage = Literal[
    "concept_search",
    "concept_selector",
    "planner",
    "generator",
]

CHARACTER_GENERATION_MODES: tuple[CharacterGenerationMode, ...] = (
    "fast",
    "balanced",
    "deep",
)
DEFAULT_CHARACTER_GENERATION_MODE: CharacterGenerationMode = "balanced"
CHARACTER_GENERATION_STAGES: tuple[CharacterGenerationStage, ...] = (
    "concept_search",
    "concept_selector",
    "planner",
    "generator",
)
STAGE_LABELS: Mapping[str, str] = MappingProxyType(
    {
        "concept_search": "Concept Search（角色构思）",
        "concept_selector": "Concept Selector（方向筛选）",
        "planner": "Planner（角色规划）",
        "generator": "Generator（正文生成）",
    }
)
PURPOSE_TO_STAGE: Mapping[str, CharacterGenerationStage] = MappingProxyType(
    {
        "character_concept_search_v2": "concept_search",
        "character_concept_selection_v2": "concept_selector",
        "character_planner_v1": "planner",
        "generation": "generator",
        "structural_recovery": "generator",
    }
)
_REQUESTED_EFFORT: Mapping[str, Mapping[CharacterGenerationStage, str]] = MappingProxyType(
    {
        "fast": {
            "concept_search": "off",
            "concept_selector": "off",
            "planner": "off",
            "generator": "off",
        },
        "balanced": {
            "concept_search": "off",
            "concept_selector": "off",
            "planner": "medium",
            "generator": "off",
        },
        "deep": {
            "concept_search": "high",
            "concept_selector": "off",
            "planner": "high",
            "generator": "off",
        },
    }
)
_DEEPSEEK_THINKING_TOGGLE_MODELS = frozenset(
    {
        DEEPSEEK_V4_FLASH_MODEL_ID,
        DEEPSEEK_V4_PRO_MODEL_ID,
        "deepseek-reasoner",
    }
)
_OPENAI_REASONING_EFFORT_PREFIXES = (
    "o1",
    "o3",
    "o4",
    "gpt-5",
)
_DEEPSEEK_NON_THINKING_CHAT_MODELS = frozenset(
    {
        "deepseek-flash",
        "deepseek-chat",
    }
)
_OPENAI_CHAT_TEMPERATURE_PREFIXES = (
    "gpt-4o",
    "gpt-4.1",
    "gpt-4-turbo",
    "gpt-3.5",
)
_CREATIVE_TEMPERATURE_BY_STAGE: Mapping[CharacterGenerationStage, float] = MappingProxyType(
    {
        "concept_search": 1.05,
        "concept_selector": 0.0,
        "planner": 1.0,
        "generator": 0.0,
    }
)

# Base budgets cover controlled non-reasoning or explicitly disabled-thinking
# calls. Reserve larger budgets for explicitly enabled thinking, with margin
# over the observed successful Pro run (Search 9,096 output tokens; Planner 14,759 output tokens).
BASE_OUTPUT_TOKEN_BUDGETS: Mapping[str, int] = MappingProxyType(
    {
        "concept_search": 5000,
        "concept_selector": 1200,
        "planner": 7000,
        "generator": 4000,
    }
)
REASONING_RESERVE_OUTPUT_TOKEN_BUDGETS: Mapping[str, int] = MappingProxyType(
    {
        "concept_search": 10000,
        "concept_selector": 2000,
        "planner": 16000,
        "generator": 6000,
    }
)


def normalize_character_generation_mode(value: object) -> CharacterGenerationMode:
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in CHARACTER_GENERATION_MODES:
            return normalized  # type: ignore[return-value]
    return DEFAULT_CHARACTER_GENERATION_MODE


def is_character_generation_v2_purpose(invocation_purpose: str) -> bool:
    return invocation_purpose in PURPOSE_TO_STAGE


def stage_for_invocation_purpose(
    invocation_purpose: str,
) -> CharacterGenerationStage | None:
    return PURPOSE_TO_STAGE.get(invocation_purpose)


@dataclass(frozen=True)
class CharacterStageReasoningDecision:
    stage: CharacterGenerationStage
    mode: CharacterGenerationMode
    requested_effort: str
    effective_thinking_mode: str
    effective_reasoning_effort: str | None
    request_overrides: Mapping[str, Any]
    fallback_reason: str | None
    note: str
    output_token_budget: int | None


def _endpoint_origin(value: str | None) -> tuple[str, str, int] | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = urlsplit(value.strip())
        scheme = parsed.scheme.lower()
        hostname = parsed.hostname
        port = parsed.port
    except ValueError:
        return None
    if scheme not in {"http", "https"} or not hostname:
        return None
    effective_port = port if port is not None else (443 if scheme == "https" else 80)
    return scheme, hostname.lower(), effective_port


def _trusted_endpoint(
    profile: ProviderProfile | None,
    base_url: str | None,
) -> str | None:
    """Return a confirmed capability endpoint identifier, or None if unconfirmed."""

    if profile is None:
        return None
    raw = (base_url or profile.default_base_url or "").strip()
    if not raw and profile.logical_provider == "openai":
        raw = "https://api.openai.com/v1"
    origin = _endpoint_origin(raw)
    if origin is None:
        return None
    if profile.logical_provider in {"deepseek", DEEPSEEK_OFFICIAL_PROVIDER_ID}:
        return "deepseek_official" if origin == _endpoint_origin(DEEPSEEK_BASE_URL) else None
    if profile.logical_provider == "openai":
        return "openai_official" if origin == _endpoint_origin("https://api.openai.com/v1") else None
    if profile.logical_provider == OPENCODE_GO_PROVIDER_ID:
        expected = _endpoint_origin(OPENCODE_GO_BASE_URL)
        return "opencode_go" if origin == expected else None
    return None


# Explicit provider + model + endpoint declarations. OpenCode Go intentionally
# has no confirmed reasoning control for any model yet; a model name containing
# "deepseek" never grants the official DeepSeek thinking toggle to a gateway.
_CONFIRMED_REASONING_CAPABILITIES: Mapping[str, Mapping[str, str]] = MappingProxyType(
    {
        "deepseek_official": MappingProxyType(
            {model: "thinking_toggle" for model in _DEEPSEEK_THINKING_TOGGLE_MODELS}
        ),
        "openai_official": MappingProxyType(
            {
                prefix: "reasoning_effort"
                for prefix in _OPENAI_REASONING_EFFORT_PREFIXES
            }
        ),
        "opencode_go": MappingProxyType({}),
    }
)


def initial_search_timeout(
    profile: ProviderProfile | None,
    model: str | None,
    base_url: str | None,
    *,
    remaining_seconds: float,
    timeout_failover: bool,
) -> float | None:
    """Borrow up to one minute for a buffered Go response, never from failover."""
    if (
        timeout_failover
        or not profile
        or profile.logical_provider != OPENCODE_GO_PROVIDER_ID
        # Both models have hit the first Search read cap on this buffered route.
        or (model or "").strip().lower() not in {"deepseek-v4.1-flash", "glm-5.3-flash"}
        or (base_url or profile.default_base_url or "").rstrip("/") != OPENCODE_GO_BASE_URL.rstrip("/")
    ):
        return None
    # Reserve two ordinary attempt windows for the remaining pipeline. On
    # shorter jobs leave the normal prompt and the adapter deadline in charge.
    available = remaining_seconds - 2 * 180.0
    return min(240.0, available) if available > 180.0 else None


def resolve_reasoning_capability(
    profile: ProviderProfile | None,
    model: str | None,
    base_url: str | None = None,
) -> str | None:
    """Return the confirmed reasoning capability for this exact route."""

    endpoint = _trusted_endpoint(profile, base_url)
    normalized_model = (model or "").strip().lower()
    if endpoint is None or not normalized_model:
        return None
    declarations = _CONFIRMED_REASONING_CAPABILITIES.get(endpoint, {})
    if endpoint == "openai_official":
        for prefix, capability in declarations.items():
            if normalized_model.startswith(prefix):
                return capability
        return None
    return declarations.get(normalized_model)


def _supports_thinking_toggle(
    profile: ProviderProfile | None,
    model: str | None,
    base_url: str | None = None,
) -> bool:
    if profile is None or not profile.capabilities.supports_thinking_toggle:
        return False
    if profile.logical_provider not in {"deepseek", DEEPSEEK_OFFICIAL_PROVIDER_ID}:
        return False
    return resolve_reasoning_capability(profile, model, base_url) == "thinking_toggle"


def _supports_reasoning_effort(
    profile: ProviderProfile | None,
    model: str | None,
    base_url: str | None = None,
) -> bool:
    if profile is None or not profile.capabilities.supports_reasoning_effort:
        return False
    if profile.logical_provider != "openai":
        return False
    return resolve_reasoning_capability(profile, model, base_url) == "reasoning_effort"


def _creative_temperature(
    profile: ProviderProfile | None,
    model: str | None,
    stage: CharacterGenerationStage,
    base_url: str | None = None,
) -> float | None:
    temperature = _CREATIVE_TEMPERATURE_BY_STAGE.get(stage)
    if profile is None or temperature is None or temperature <= 0:
        return None
    if profile.transport_family is not TransportFamily.OPENAI_CHAT_COMPLETIONS:
        return None
    normalized_model = (model or "").strip().lower()
    if profile.logical_provider in {"deepseek", DEEPSEEK_OFFICIAL_PROVIDER_ID}:
        if (
            normalized_model in _DEEPSEEK_NON_THINKING_CHAT_MODELS
            and _trusted_endpoint(profile, base_url) == "deepseek_official"
        ):
            return temperature
        return None
    if (
        profile.logical_provider == "openai"
        and normalized_model.startswith(_OPENAI_CHAT_TEMPERATURE_PREFIXES)
        and _trusted_endpoint(profile, base_url) == "openai_official"
    ):
        return temperature
    return None


def output_token_budget_for_stage(
    stage: CharacterGenerationStage,
    *,
    mode: CharacterGenerationMode,
    effective_thinking_mode: str,
) -> int | None:
    """Return the local stage cap, or let the provider set its own limit."""

    if effective_thinking_mode == "provider_default":
        return None
    reserve = effective_thinking_mode == "enabled"
    table = (
        REASONING_RESERVE_OUTPUT_TOKEN_BUDGETS
        if reserve
        else BASE_OUTPUT_TOKEN_BUDGETS
    )
    return int(table[stage])


def resolve_character_generation_stage_reasoning(
    profile: ProviderProfile | None,
    model: str | None,
    stage: CharacterGenerationStage,
    mode: str | CharacterGenerationMode = DEFAULT_CHARACTER_GENERATION_MODE,
    *,
    base_url: str | None = None,
) -> CharacterStageReasoningDecision:
    normalized_mode = normalize_character_generation_mode(mode)
    requested = _REQUESTED_EFFORT[normalized_mode][stage]
    toggle_supported = _supports_thinking_toggle(profile, model, base_url)
    effort_supported = _supports_reasoning_effort(profile, model, base_url)
    unconfirmed_opencode_go = (
        profile is not None
        and profile.logical_provider == OPENCODE_GO_PROVIDER_ID
        and not toggle_supported
        and not effort_supported
    )
    overrides: dict[str, Any] = {}
    fallback_reason: str | None = None
    note: str
    effective_effort: str | None = None

    if requested == "off":
        if toggle_supported:
            overrides["thinking"] = "disabled"
            effective_thinking_mode = "disabled"
            note = "关闭额外思考"
        elif effort_supported:
            # OpenAI reasoning models do not expose a reliable off switch in
            # this adapter; never invent an unsupported parameter.
            effective_thinking_mode = "provider_default"
            fallback_reason = "OFF_UNSUPPORTED"
            note = "当前模型不支持关闭推理开关；保持服务商默认"
        elif profile is None:
            effective_thinking_mode = "not_applicable"
            note = "未配置 Provider 推理控制；使用阶段默认预算"
        elif profile.logical_provider in {"deepseek", DEEPSEEK_OFFICIAL_PROVIDER_ID}:
            # Known non-thinking chat models and unknown DeepSeek models do not
            # receive a new reasoning parameter from this stage policy.
            if (model or "").strip().lower() in _DEEPSEEK_NON_THINKING_CHAT_MODELS:
                effective_thinking_mode = "not_applicable"
                note = "普通对话模型，不启用额外思考"
            else:
                effective_thinking_mode = "provider_default"
                fallback_reason = "MODEL_REASONING_CAPABILITY_UNKNOWN"
                note = "未确认该模型的推理参数支持；保持服务商默认"
        elif profile.logical_provider == "openai" and (model or "").strip().lower().startswith(
            _OPENAI_CHAT_TEMPERATURE_PREFIXES
        ):
            effective_thinking_mode = "not_applicable"
            note = "普通对话模型，不启用额外思考"
        elif unconfirmed_opencode_go:
            effective_thinking_mode = "provider_default"
            fallback_reason = "OPENCODE_GO_REASONING_CONTROL_UNCONFIRMED"
            note = "OpenCode Go 未确认当前模型支持推理参数；保持服务商默认；可将支持推理控制的模型设为备用"
        else:
            effective_thinking_mode = "provider_default"
            fallback_reason = "REASONING_CONTROL_UNSUPPORTED"
            note = "当前服务商不支持额外思考参数；保持服务商默认行为"
    elif effort_supported:
        effective_effort = requested if requested in {"low", "medium", "high"} else "medium"
        overrides["reasoning_effort"] = effective_effort
        effective_thinking_mode = "enabled"
        note = f"开启推理（强度：{effective_effort}）"
    elif toggle_supported:
        if requested == "high":
            overrides["thinking"] = "enabled"
            effective_thinking_mode = "enabled"
            note = "开启额外思考（服务商仅支持开关，不提供强度分档）"
        else:
            # Bounded reasoning is not exposed by the direct DeepSeek toggle.
            # Prefer the bounded/latency-safe fallback and report it honestly.
            overrides["thinking"] = "disabled"
            effective_thinking_mode = "disabled"
            fallback_reason = "BOUNDED_REASONING_UNSUPPORTED"
            note = "服务商不支持有界推理强度；均衡模式回退为关闭额外思考"
    elif profile is None:
        effective_thinking_mode = "not_applicable"
        fallback_reason = "REASONING_CONTROL_UNSUPPORTED"
        note = "未配置 Provider 推理控制；使用阶段默认预算"
    elif unconfirmed_opencode_go:
        effective_thinking_mode = "provider_default"
        fallback_reason = "OPENCODE_GO_REASONING_CONTROL_UNCONFIRMED"
        note = "OpenCode Go 未确认当前模型支持推理参数；保持服务商默认；可将支持推理控制的模型设为备用"
    else:
        effective_thinking_mode = "provider_default"
        fallback_reason = "REASONING_CONTROL_UNSUPPORTED"
        note = "当前服务商/模型不支持推理强度参数；保持服务商默认行为"

    # Creative temperature is only added when no reasoning control was sent.
    if not overrides:
        temperature = _creative_temperature(profile, model, stage, base_url)
        if temperature is not None:
            overrides["temperature"] = temperature

    output_budget = output_token_budget_for_stage(
        stage,
        mode=normalized_mode,
        effective_thinking_mode=effective_thinking_mode,
    )
    return CharacterStageReasoningDecision(
        stage=stage,
        mode=normalized_mode,
        requested_effort=requested,
        effective_thinking_mode=effective_thinking_mode,
        effective_reasoning_effort=effective_effort,
        request_overrides=MappingProxyType(overrides),
        fallback_reason=fallback_reason,
        note=note,
        output_token_budget=output_budget,
    )


def resolve_character_generation_reasoning_decision(
    profile: ProviderProfile | None,
    model: str | None,
    invocation_purpose: str,
    mode: str | CharacterGenerationMode = DEFAULT_CHARACTER_GENERATION_MODE,
    *,
    base_url: str | None = None,
) -> CharacterStageReasoningDecision | None:
    stage = stage_for_invocation_purpose(invocation_purpose)
    if stage is None:
        return None
    return resolve_character_generation_stage_reasoning(
        profile, model, stage, mode, base_url=base_url
    )


def character_generation_reasoning_plan(
    profile: ProviderProfile | None,
    model: str | None,
    mode: str | CharacterGenerationMode = DEFAULT_CHARACTER_GENERATION_MODE,
    *,
    base_url: str | None = None,
) -> list[dict[str, Any]]:
    """Return a UI-safe summary of requested versus effective stage controls."""

    normalized_mode = normalize_character_generation_mode(mode)
    plan: list[dict[str, Any]] = []
    for stage in CHARACTER_GENERATION_STAGES:
        decision = resolve_character_generation_stage_reasoning(
            profile, model, stage, normalized_mode, base_url=base_url
        )
        plan.append(
            {
                "stage": stage,
                "label": STAGE_LABELS[stage],
                "requested_effort": decision.requested_effort,
                "effective_thinking_mode": decision.effective_thinking_mode,
                "effective_reasoning_effort": decision.effective_reasoning_effort,
                "effective_max_output_tokens": decision.output_token_budget,
                "fallback_reason": decision.fallback_reason,
                "note": decision.note,
            }
        )
    return plan


__all__ = [
    "BASE_OUTPUT_TOKEN_BUDGETS",
    "CHARACTER_GENERATION_MODES",
    "CHARACTER_GENERATION_STAGES",
    "CharacterGenerationMode",
    "CharacterGenerationStage",
    "CharacterStageReasoningDecision",
    "DEFAULT_CHARACTER_GENERATION_MODE",
    "PURPOSE_TO_STAGE",
    "REASONING_RESERVE_OUTPUT_TOKEN_BUDGETS",
    "STAGE_LABELS",
    "character_generation_reasoning_plan",
    "is_character_generation_v2_purpose",
    "normalize_character_generation_mode",
    "output_token_budget_for_stage",
    "resolve_character_generation_reasoning_decision",
    "resolve_character_generation_stage_reasoning",
    "resolve_reasoning_capability",
    "stage_for_invocation_purpose",
]
