"""Character Generation V2 waiting-time policy.

The policy is intentionally separate from provider routing and reasoning
budgets. It controls only how long the local client may wait for a single
Provider request or for the whole Character V2 task:

* ``default`` preserves the existing stage prompts and the registered
  OpenCode Go first-Search extension.
* ``custom`` replaces the per-stage request window and optionally the whole
  task limit. Stage values may sum past the task limit; later stages then have
  only the remaining task time.

No value in this module changes a model, credential, response contract,
reasoning budget or prompt content.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Mapping

DEFAULT_TIMEOUT_MODE = "default"
CUSTOM_TIMEOUT_MODE = "custom"
GENERATION_TIMEOUT_MODES = (DEFAULT_TIMEOUT_MODE, CUSTOM_TIMEOUT_MODE)

DEFAULT_STAGE_REQUEST_TIMEOUT_SECONDS = 180
DEFAULT_CUSTOM_STAGE_TIMEOUT_SECONDS = 180
DEFAULT_CUSTOM_TOTAL_TASK_TIMEOUT_SECONDS = 600
MIN_STAGE_REQUEST_TIMEOUT_SECONDS = 1
MAX_STAGE_REQUEST_TIMEOUT_SECONDS = 300
MIN_TOTAL_TASK_TIMEOUT_SECONDS = 1
MAX_TOTAL_TASK_TIMEOUT_SECONDS = 600
TRANSPORT_HARD_CAP_SECONDS = 300
GENERATOR_STAGE_BUDGET_SECONDS = 240
INITIAL_SEARCH_EXTENSION_SECONDS = 240

STAGE_TIMEOUT_KEYS = (
    "concept_search",
    "concept_selector",
    "planner",
    "generator",
)
STAGE_TIMEOUT_LABELS: Mapping[str, str] = MappingProxyType(
    {
        "concept_search": "角色构思",
        "concept_selector": "方向筛选",
        "planner": "角色规划",
        "generator": "正文生成",
    }
)
DEFAULT_STAGE_TIMEOUTS: Mapping[str, int] = MappingProxyType(
    {
        stage: DEFAULT_CUSTOM_STAGE_TIMEOUT_SECONDS
        for stage in STAGE_TIMEOUT_KEYS
    }
)

GENERATION_TIMEOUT_NOTE = (
    "等待上限决定客户端最多等待多久；模型实际生成速度由服务商、实际调用和推理预算决定。"
)
GENERATION_TIMEOUT_OVERFLOW_NOTE = (
    "四个阶段的上限可以相加超过整轮任务上限；后续阶段只能使用整轮剩余时间。"
)
GENERATION_TIMEOUT_DEFAULT_NOTE = (
    "默认策略保留现有阶段等待窗口，以及 OpenCode Go DeepSeek V4.1 Flash / "
    "GLM 5.3 Flash 首次角色构思的延长窗口。"
)


class CharacterGenerationTimeoutError(ValueError):
    """A user-facing timeout policy validation error with a field and range."""

    def __init__(
        self,
        field: str,
        message: str,
        *,
        minimum: int | None = None,
        maximum: int | None = None,
    ) -> None:
        super().__init__(message)
        self.field = field
        self.message = message
        self.minimum = minimum
        self.maximum = maximum


def _normalize_mode(value: object) -> str:
    if isinstance(value, str):
        normalized = value.strip().lower()
        if normalized in GENERATION_TIMEOUT_MODES:
            return normalized
    raise CharacterGenerationTimeoutError(
        "generation_timeout.mode",
        "等待时间策略必须是 default（使用默认策略）或 custom（自定义）。",
    )


def _normalize_seconds(
    value: object,
    *,
    field: str,
    minimum: int,
    maximum: int,
    required: bool,
) -> int | None:
    if value is None:
        if required:
            raise CharacterGenerationTimeoutError(
                field,
                f"{field} 为必填项，必须是 {minimum} 到 {maximum} 之间的整数秒。",
                minimum=minimum,
                maximum=maximum,
            )
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise CharacterGenerationTimeoutError(
            field,
            f"{field} 必须是 {minimum} 到 {maximum} 之间的整数秒。",
            minimum=minimum,
            maximum=maximum,
        )
    if value < minimum or value > maximum:
        raise CharacterGenerationTimeoutError(
            field,
            f"{field} 必须在 {minimum} 到 {maximum} 秒之间。",
            minimum=minimum,
            maximum=maximum,
        )
    return value


def _normalize_parts(
    *,
    mode: object,
    stage_seconds: Mapping[str, object] | None,
    total_seconds: object,
) -> tuple[str, dict[str, int], int | None]:
    normalized_mode = _normalize_mode(mode)
    raw_stages = dict(stage_seconds or {})
    unknown = set(raw_stages) - set(STAGE_TIMEOUT_KEYS)
    if unknown:
        raise CharacterGenerationTimeoutError(
            "generation_timeout.stage_seconds",
            "等待时间只允许配置角色构思、方向筛选、角色规划和正文生成四个阶段。",
        )
    custom = normalized_mode == CUSTOM_TIMEOUT_MODE
    if not custom:
        return normalized_mode, dict(DEFAULT_STAGE_TIMEOUTS), None
    normalized_stages: dict[str, int] = {}
    for stage in STAGE_TIMEOUT_KEYS:
        value = _normalize_seconds(
            raw_stages.get(stage),
            field=f"generation_timeout.stage_seconds.{stage}",
            minimum=MIN_STAGE_REQUEST_TIMEOUT_SECONDS,
            maximum=MAX_STAGE_REQUEST_TIMEOUT_SECONDS,
            required=custom,
        )
        normalized_stages[stage] = (
            value
            if value is not None
            else DEFAULT_STAGE_TIMEOUTS[stage]
        )
    normalized_total = _normalize_seconds(
        total_seconds,
        field="generation_timeout.total_seconds",
        minimum=MIN_TOTAL_TASK_TIMEOUT_SECONDS,
        maximum=MAX_TOTAL_TASK_TIMEOUT_SECONDS,
        required=custom,
    )
    if not custom:
        normalized_total = None
    return normalized_mode, normalized_stages, normalized_total


def normalize_generation_timeout_policy(
    *,
    mode: object = DEFAULT_TIMEOUT_MODE,
    stage_seconds: Mapping[str, object] | None = None,
    total_seconds: object = None,
) -> "GenerationTimeoutPolicy":
    normalized_mode, normalized_stages, normalized_total = _normalize_parts(
        mode=mode,
        stage_seconds=stage_seconds,
        total_seconds=total_seconds,
    )
    return GenerationTimeoutPolicy(
        mode=normalized_mode,
        stage_seconds=normalized_stages,
        total_seconds=normalized_total,
    )


@dataclass(frozen=True)
class GenerationTimeoutPolicy:
    """Validated local waiting limits for one Character V2 task snapshot."""

    mode: str = DEFAULT_TIMEOUT_MODE
    stage_seconds: Mapping[str, int] = field(
        default_factory=lambda: dict(DEFAULT_STAGE_TIMEOUTS)
    )
    total_seconds: int | None = None

    def __post_init__(self) -> None:
        normalized_mode, normalized_stages, normalized_total = _normalize_parts(
            mode=self.mode,
            stage_seconds=self.stage_seconds,
            total_seconds=self.total_seconds,
        )
        object.__setattr__(self, "mode", normalized_mode)
        object.__setattr__(
            self,
            "stage_seconds",
            MappingProxyType(dict(normalized_stages)),
        )
        object.__setattr__(self, "total_seconds", normalized_total)

    @property
    def custom(self) -> bool:
        return self.mode == CUSTOM_TIMEOUT_MODE

    def fingerprint(self) -> str:
        payload = {
            "mode": self.mode,
            "stage_seconds": {
                stage: self.stage_seconds[stage] for stage in STAGE_TIMEOUT_KEYS
            },
            "total_seconds": self.total_seconds,
        }
        return hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode(
                "utf-8"
            )
        ).hexdigest()

    def to_dict(self) -> dict[str, Any]:
        return {
            "mode": self.mode,
            "stage_seconds": {
                stage: self.stage_seconds[stage] for stage in STAGE_TIMEOUT_KEYS
            },
            "total_seconds": self.total_seconds,
        }

    @classmethod
    def from_mapping(cls, value: object) -> "GenerationTimeoutPolicy":
        if value is None:
            return default_generation_timeout_policy()
        if not isinstance(value, Mapping):
            raise CharacterGenerationTimeoutError(
                "generation_timeout",
                "等待时间配置格式无效。",
            )
        raw_stages = value.get("stage_seconds")
        if raw_stages is not None and not isinstance(raw_stages, Mapping):
            raise CharacterGenerationTimeoutError(
                "generation_timeout.stage_seconds",
                "等待时间阶段配置格式无效。",
            )
        return normalize_generation_timeout_policy(
            mode=value.get("mode", DEFAULT_TIMEOUT_MODE),
            stage_seconds=raw_stages if isinstance(raw_stages, Mapping) else None,
            total_seconds=value.get("total_seconds"),
        )


def default_generation_timeout_policy() -> GenerationTimeoutPolicy:
    return GenerationTimeoutPolicy(
        mode=DEFAULT_TIMEOUT_MODE,
        stage_seconds=dict(DEFAULT_STAGE_TIMEOUTS),
        total_seconds=None,
    )


def effective_stage_request_timeout_seconds(
    policy: GenerationTimeoutPolicy | None,
    stage: str,
    *,
    remaining_seconds: float | None = None,
    stage_budget_seconds: float | None = None,
    transport_cap_seconds: float = TRANSPORT_HARD_CAP_SECONDS,
) -> float | None:
    """Return the custom single-request window after all existing caps.

    ``None`` means the stage keeps its existing prompt window (default mode).
    The adapter still applies the same cap again immediately before transport,
    so a changing remaining deadline can only shorten the real attempt.
    """

    if policy is None or policy.mode != CUSTOM_TIMEOUT_MODE:
        return None
    if stage not in STAGE_TIMEOUT_KEYS:
        raise ValueError("unknown Character V2 stage")
    limits: list[float] = [
        float(policy.stage_seconds[stage]),
        float(transport_cap_seconds),
    ]
    if stage_budget_seconds is not None:
        limits.append(float(stage_budget_seconds))
    if remaining_seconds is not None:
        limits.append(float(remaining_seconds))
    effective = min(limits)
    return effective if effective >= 1.0 else 1.0


def generation_timeout_snapshot(
    policy: GenerationTimeoutPolicy | None = None,
) -> dict[str, Any]:
    active = policy or default_generation_timeout_policy()
    return {
        "generation_timeout_mode": active.mode,
        "generation_timeout_stage_seconds": {
            stage: active.stage_seconds[stage] for stage in STAGE_TIMEOUT_KEYS
        },
        "generation_timeout_total_seconds": active.total_seconds,
        "generation_timeout_defaults": {
            "mode": DEFAULT_TIMEOUT_MODE,
            "stage_seconds": dict(DEFAULT_STAGE_TIMEOUTS),
            "total_seconds": None,
            "initial_search_extension_seconds": INITIAL_SEARCH_EXTENSION_SECONDS,
            "initial_search_extension_models": [
                "deepseek-v4.1-flash",
                "glm-5.3-flash",
            ],
        },
        "generation_timeout_limits": {
            "stage_min_seconds": MIN_STAGE_REQUEST_TIMEOUT_SECONDS,
            "stage_max_seconds": MAX_STAGE_REQUEST_TIMEOUT_SECONDS,
            "total_min_seconds": MIN_TOTAL_TASK_TIMEOUT_SECONDS,
            "total_max_seconds": MAX_TOTAL_TASK_TIMEOUT_SECONDS,
            "transport_hard_cap_seconds": TRANSPORT_HARD_CAP_SECONDS,
            "generator_stage_budget_seconds": GENERATOR_STAGE_BUDGET_SECONDS,
        },
        "generation_timeout_note": GENERATION_TIMEOUT_NOTE,
        "generation_timeout_overflow_note": GENERATION_TIMEOUT_OVERFLOW_NOTE,
        "generation_timeout_default_note": GENERATION_TIMEOUT_DEFAULT_NOTE,
    }


__all__ = [
    "CUSTOM_TIMEOUT_MODE",
    "CharacterGenerationTimeoutError",
    "DEFAULT_CUSTOM_STAGE_TIMEOUT_SECONDS",
    "DEFAULT_CUSTOM_TOTAL_TASK_TIMEOUT_SECONDS",
    "DEFAULT_STAGE_REQUEST_TIMEOUT_SECONDS",
    "DEFAULT_STAGE_TIMEOUTS",
    "DEFAULT_TIMEOUT_MODE",
    "GENERATION_TIMEOUT_DEFAULT_NOTE",
    "GENERATION_TIMEOUT_MODES",
    "GENERATION_TIMEOUT_NOTE",
    "GENERATION_TIMEOUT_OVERFLOW_NOTE",
    "GENERATOR_STAGE_BUDGET_SECONDS",
    "GenerationTimeoutPolicy",
    "INITIAL_SEARCH_EXTENSION_SECONDS",
    "MAX_STAGE_REQUEST_TIMEOUT_SECONDS",
    "MAX_TOTAL_TASK_TIMEOUT_SECONDS",
    "MIN_STAGE_REQUEST_TIMEOUT_SECONDS",
    "MIN_TOTAL_TASK_TIMEOUT_SECONDS",
    "STAGE_TIMEOUT_KEYS",
    "STAGE_TIMEOUT_LABELS",
    "TRANSPORT_HARD_CAP_SECONDS",
    "default_generation_timeout_policy",
    "effective_stage_request_timeout_seconds",
    "generation_timeout_snapshot",
    "normalize_generation_timeout_policy",
]
