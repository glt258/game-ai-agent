"""Designer-facing mechanism intent, before deterministic Runtime mapping."""

from __future__ import annotations

from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator, model_validator

from character_intelligence.combat_skillkit_creative_ir import (
    ALL_SKILL_SLOTS,
    SkillMechanicIntentIRV1,
    StateReferenceIRV1,
)

COMBAT_SKILLKIT_MECHANISM_INTENT_V1 = "combat_skillkit_mechanism_intent_v1"
COMBAT_SKILLKIT_MECHANISM_INTENT_V2 = "combat_skillkit_mechanism_intent_v2"
_PLAN_SLOT = Literal.__getitem__(ALL_SKILL_SLOTS)
_ROLE_ANNOTATION = SkillMechanicIntentIRV1.model_fields["role_in_loop"].annotation
_PLAN_ROLE = next(item for item in get_args(_ROLE_ANNOTATION) if item is not type(None))
_COST_ANNOTATION = SkillMechanicIntentIRV1.model_fields["activation_cost_mode"].annotation
_ACTIVATION_COST = next(item for item in get_args(_COST_ANNOTATION) if item is not type(None))
_STATE_ID = StateReferenceIRV1.model_fields["id"].rebuild_annotation()

_Moment = Literal[
    "cast",
    "own_impact",
    "ally_impact",
    "switch_in",
    "target_lost",
    "state_spent",
    "first_beat",
    "second_beat",
    "projectile_turn",
    "echo_opens",
    "crosses_echo",
    "split_impact",
    "cluster_ready",
    "projectile_tracks",
]
_Meaning = Literal[
    "gain",
    "spend",
    "open",
    "consume",
    "clear",
    "strike",
    "react",
    "assist",
    "observe",
]
_Recipient = Literal[
    "self",
    "enemy",
    "selected_enemy",
    "all_enemies",
    "ally",
    "next_ally",
    "team",
    "partner",
]


class _StrictIntentModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class _Mode(_StrictIntentModel):
    name: str = Field(min_length=1, max_length=24)
    condition: str = Field(min_length=1, max_length=80)


class _Role(_StrictIntentModel):
    role_in_loop: _PLAN_ROLE
    duty: str = Field(min_length=1, max_length=64)
    cost: _ACTIVATION_COST | None = None
    modes: list[_Mode] = Field(default_factory=list, max_length=2)
    constraints: list[str] = Field(default_factory=list, max_length=6)


class _ActiveRole(_Role):
    cost: _ACTIVATION_COST


class _Roles(_StrictIntentModel):
    basic_attack: _Role
    passive: _Role
    e: _ActiveRole
    q: _ActiveRole
    support: _Role
    r: _Role | None


class _Step(_StrictIntentModel):
    """Semantic choice step without a model-authored Runtime event ID."""

    slot: _PLAN_SLOT
    effect: _Meaning
    on: str | None = None
    when: _Moment | None = Field(
        default=None, description="缺少明确时点时为 null。省略或填 null 均会返回 NEEDS_DECISION。"
    )
    mode: str | None = None


class _Effect(_Step):
    text: str = Field(min_length=1, max_length=64)
    recipient: _Recipient
    alternate_moments: list[_Moment] = Field(default_factory=list, max_length=3)
    marked_target: bool = False
    reacting_to: list[_PLAN_SLOT] = Field(default_factory=list, max_length=6)
    gap: str | None = Field(
        default=None,
        min_length=1,
        max_length=120,
        description="未实现时点的能力缺口。完整效果可省略此说明，由映射器记录已知缺口及来源。",
    )
    collaboration: _PLAN_SLOT | None = None
    benefit: str | None = Field(default=None, min_length=1, max_length=120)


class _State(_StrictIntentModel):
    state_id: _STATE_ID
    name: str
    purpose: str
    lifetime: Literal["timed", "persistent", "event_bound"]
    ends_when: _Moment | None = None


class _Risk(_StrictIntentModel):
    kind: Literal["window_expires", "forgo_later_opportunity", "other"]
    consequence: str = Field(min_length=1, pattern=r"\S")


class _Choice(_StrictIntentModel):
    action: str
    condition: str
    benefit: str
    risk: _Risk | None = Field(description="操作的实际后果或机会成本。未明确时填 null 并返回待决。")
    window: _STATE_ID | None = None
    steps: list[_Step] = Field(default_factory=list, max_length=12)


class _Feature(_StrictIntentModel):
    feature: str
    slots: list[_PLAN_SLOT]
    promise: str


class CombatSkillKitMechanismIntentV1(_StrictIntentModel):
    """Mechanism intent that a deterministic adapter can lower for B2."""

    schema_version: Literal[COMBAT_SKILLKIT_MECHANISM_INTENT_V1]
    roles: _Roles
    effects: list[_Effect] = Field(max_length=36)
    states: list[_State] = Field(default_factory=list, max_length=6)
    choices: list[_Choice] = Field(default_factory=list, max_length=3)
    features: list[_Feature] = Field(default_factory=list, max_length=8)


_LocalReference = str


class _IntentStepV2(_StrictIntentModel):
    """Reference one semantic effect without copying its fields into a choice."""

    effect_ref: _LocalReference = Field(min_length=2, max_length=32, pattern=r"^[a-z][a-z0-9_]*$")


def _effect_v2_json_schema(schema: dict) -> None:
    """Keep effect-specific State reference limits visible to the model."""
    schema.setdefault("allOf", []).append(
        {
            "if": {
                "properties": {"effect": {"enum": ["strike", "assist", "observe"]}},
                "required": ["effect"],
            },
            "then": {"properties": {"state_ref": {"type": "null"}}},
        }
    )


class _EffectV2(_StrictIntentModel):
    """Typed mechanism effect with separate frozen Resource and local State links."""

    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        json_schema_extra=_effect_v2_json_schema,
    )

    effect_ref: _LocalReference = Field(min_length=2, max_length=32, pattern=r"^[a-z][a-z0-9_]*$")
    slot: _PLAN_SLOT
    effect: _Meaning
    text: str = Field(min_length=1, max_length=64)
    recipient: _Recipient
    when: _Moment | None = Field(
        default=None, description="缺少明确时点时为 null；此效果将保留为待决项。"
    )
    resource_ref: _LocalReference | None = Field(
        default=None, min_length=1, max_length=40, pattern=r"^[a-z][a-z0-9_]*$"
    )
    state_ref: _STATE_ID | None = Field(
        default=None,
        description=(
            "仅 open/consume/clear/react 可使用 state_ref；strike、assist、observe 不支持 State 引用。"
        ),
    )
    mode: str | None = None
    alternate_moments: list[_Moment] = Field(default_factory=list, max_length=3)
    marked_target: bool = False
    reacting_to: list[_PLAN_SLOT] = Field(default_factory=list, max_length=6)
    gap_ref: _LocalReference | None = Field(
        default=None, min_length=1, max_length=40, pattern=r"^[a-z][a-z0-9_]*$"
    )
    gap: str | None = Field(default=None, min_length=1, max_length=120)
    feature_refs: list[_LocalReference] = Field(
        default_factory=list,
        max_length=8,
        json_schema_extra={"uniqueItems": True},
    )
    team_synergy_refs: list[_LocalReference] = Field(
        default_factory=list,
        max_length=4,
        json_schema_extra={"uniqueItems": True},
    )
    collaboration: _PLAN_SLOT | None = None
    benefit: str | None = Field(default=None, min_length=1, max_length=120)

    @field_validator("feature_refs", "team_synergy_refs")
    @classmethod
    def require_unique_effect_references(
        cls, references: list[str], info: ValidationInfo
    ) -> list[str]:
        if len(references) != len(set(references)):
            raise ValueError(f"{info.field_name} cannot repeat a reference within one effect.")
        return references

    @field_validator("state_ref")
    @classmethod
    def require_supported_state_reference(
        cls, state_ref: str | None, info: ValidationInfo
    ) -> str | None:
        if state_ref is not None and info.data.get("effect") not in {
            "open",
            "consume",
            "clear",
            "react",
        }:
            raise ValueError(
                "state_ref is only supported for open, consume, clear, and react effects."
            )
        return state_ref

    @model_validator(mode="after")
    def require_reference_namespace(self) -> "_EffectV2":
        if self.gap_ref is not None and self.gap is not None:
            raise ValueError("Use a frozen gap_ref or a new gap description, not both.")
        if self.effect in {"gain", "spend"}:
            if self.resource_ref is None or self.state_ref is not None:
                raise ValueError("Resource gain/spend requires resource_ref only.")
        elif self.effect in {"open", "consume", "clear", "react"}:
            if self.state_ref is None or self.resource_ref is not None:
                raise ValueError("State operations require state_ref only.")
        elif self.resource_ref is not None:
            raise ValueError("Only resource gain/spend may use resource_ref.")
        return self


class _StateV2(_StrictIntentModel):
    state_ref: _STATE_ID
    name: str = Field(min_length=1, max_length=48)
    purpose: str = Field(min_length=1, max_length=120)
    lifetime: Literal["timed", "persistent", "event_bound"]
    ends_when: _Moment | None = None


class _ChoiceV2(_StrictIntentModel):
    choice_ref: _LocalReference = Field(min_length=1, max_length=40, pattern=r"^[a-z][a-z0-9_]*$")
    opportunity_cost_ref: _LocalReference = Field(
        min_length=1,
        max_length=40,
        pattern=r"^[a-z][a-z0-9_]*$",
        description="必须引用同一 frozen_bindings.choices 项中的机会成本。",
    )
    condition: str = Field(min_length=1, max_length=120)
    benefit: str = Field(min_length=1, max_length=120)
    risk: _Risk | None = Field(
        description=(
            "risk.consequence 可补充本分支风险细节；冻结机会成本由 opportunity_cost_ref 绑定。"
            "无法说明分支风险时填 null，由映射器返回待决。"
        )
    )
    window_state_ref: _STATE_ID | None = None
    steps: list[_IntentStepV2] = Field(default_factory=list, max_length=12)


class _FeatureBindingV2(_StrictIntentModel):
    feature_ref: _LocalReference = Field(min_length=1, max_length=40, pattern=r"^[a-z][a-z0-9_]*$")
    slots: list[_PLAN_SLOT] = Field(max_length=6)
    promise: str = Field(min_length=1, max_length=120)


class CombatSkillKitMechanismIntentV2(_StrictIntentModel):
    """B1 intent whose semantic references bind to Stage A or local States."""

    schema_version: Literal[COMBAT_SKILLKIT_MECHANISM_INTENT_V2]
    roles: _Roles
    effects: list[_EffectV2] = Field(max_length=36)
    states: list[_StateV2] = Field(default_factory=list, max_length=6)
    choices: list[_ChoiceV2] = Field(default_factory=list, max_length=3)
    feature_bindings: list[_FeatureBindingV2] = Field(default_factory=list, max_length=8)
