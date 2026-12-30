"""Versioned whole-character combat kit contract for the local designer.

The contract keeps authoring facts structured while allowing nested effect and
state records to evolve without introducing an action-game runtime.
"""

from __future__ import annotations

from math import isfinite
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from combat_semantics.mechanic_ir import MechanicProgramV1

COMBAT_SKILLKIT_V2 = "combat-skillkit/2.0"
REQUIRED_SKILL_SLOTS = ("basic_attack", "passive", "e", "q", "support")
ALL_SKILL_SLOTS = (*REQUIRED_SKILL_SLOTS, "r")
MAX_SKILL_LEVEL = 15
CONSTELLATION_3_SKILL_LEVEL_BONUS = 3
CONSTELLATION_3_SKILL_SLOTS_WITHOUT_R = ("basic_attack", "e", "q")
CONSTELLATION_3_SKILL_SLOTS_WITH_R = (*CONSTELLATION_3_SKILL_SLOTS_WITHOUT_R, "r")
CONSTELLATION_3_FIXED_EFFECT_WITHOUT_R = (
    "普通攻击、E 技能和 Q 技能的等级分别提高 3 级；技能等级最高不超过 15 级。被动与 Support 不受影响。"
)
CONSTELLATION_3_FIXED_EFFECT_WITH_R = (
    "普通攻击、E 技能、Q 技能和 R 技能的等级分别提高 3 级；技能等级最高不超过 15 级。被动与 Support 不受影响。"
)
_C3_SKILL_FALLBACK_LABELS = {
    "basic_attack": "普通攻击",
    "e": "E 技能",
    "q": "Q 技能",
    "r": "R 技能",
    "passive": "被动",
    "support": "Support",
}


def _c3_skill_display_label(slot: str, skills: dict[str, Any] | Any | None) -> str:
    if isinstance(skills, dict) or hasattr(skills, "get"):
        entry = skills.get(slot)
        raw_name = (
            entry.get("name")
            if isinstance(entry, dict) or hasattr(entry, "get")
            else getattr(entry, "name", None)
        )
        if isinstance(raw_name, str) and raw_name.strip():
            return f"「{raw_name.strip()}」"
    return _C3_SKILL_FALLBACK_LABELS[slot]


def _join_c3_skill_labels(labels: list[str]) -> str:
    if len(labels) <= 1:
        return "".join(labels)
    return f"{'、'.join(labels[:-1])}和{labels[-1]}"


def format_constellation_3_fixed_effect(
    *,
    include_r: bool = False,
    skills: dict[str, Any] | Any | None = None,
) -> str:
    """Format canonical C3 +3 skill-level effect using saved skill names when available."""

    if not skills:
        return (
            CONSTELLATION_3_FIXED_EFFECT_WITH_R
            if include_r
            else CONSTELLATION_3_FIXED_EFFECT_WITHOUT_R
        )
    boosted_slots = (
        CONSTELLATION_3_SKILL_SLOTS_WITH_R
        if include_r
        else CONSTELLATION_3_SKILL_SLOTS_WITHOUT_R
    )
    boosted = _join_c3_skill_labels(
        [_c3_skill_display_label(slot, skills) for slot in boosted_slots]
    )
    excluded = (
        f"{_c3_skill_display_label('passive', skills)}与"
        f"{_c3_skill_display_label('support', skills)}"
    )
    return (
        f"{boosted}的等级分别提高 {CONSTELLATION_3_SKILL_LEVEL_BONUS} 级；"
        f"技能等级最高不超过 {MAX_SKILL_LEVEL} 级。{excluded}不受影响。"
    )
AXIS_MODE_MODIFIER_FIELDS = frozenset(
    {
        "action_time_seconds",
        "axis_duration_seconds",
        "first_beat_window_seconds",
        "maximum_gap_after_first_beat_seconds",
        "second_beat_gap_bonus_seconds",
    }
)


class EventSourceIdentityV2(BaseModel):
    """Attribute a derived combat event to its original action and actors."""

    model_config = ConfigDict(extra="forbid")

    actor_id: str | None = None
    owner_actor_id: str | None = None
    target_id: str | None = None
    source_action_id: str | None = None
    source_skill_id: str | None = None
    cause_damage_id: str | None = None


class CombatEffectV2(BaseModel):
    """One event-driven effect; magnitude and trigger remain explicit data."""

    model_config = ConfigDict(extra="forbid")

    effect_id: str = Field(min_length=1)
    event: str = Field(min_length=1)
    operation: str = Field(min_length=1)
    target: str = Field(min_length=1)
    amount: float | None = None
    unit: str | None = None
    source: EventSourceIdentityV2
    once_per_action: bool = False
    details: dict[str, Any] = Field(default_factory=dict)


class CombatSkillModeV2(BaseModel):
    """A branch of one skill, such as a tap/hold or抢轴/稳轴 mode."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1)
    description: str = ""
    conditions: list[dict[str, Any]] = Field(default_factory=list)
    effects: list[CombatEffectV2] = Field(default_factory=list)
    resource_rules: list[dict[str, Any]] = Field(default_factory=list)
    state_transitions: list[dict[str, Any]] = Field(default_factory=list)
    source_details: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_axis_timing(self) -> "CombatSkillModeV2":
        for field_name in AXIS_MODE_MODIFIER_FIELDS:
            value = self.source_details.get(field_name)
            if value is None:
                continue
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not isfinite(value)
                or value < 0
            ):
                raise ValueError(f"source_details.{field_name} must be a finite non-negative number")
        return self


class CombatSkillV2(BaseModel):
    """Structured slot data; R can be explicitly absent without a fake action."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["DEFINED", "UNRESOLVED", "NO_SKILL"] = "DEFINED"
    name: str | None = None
    description: str = ""
    input_type: str | None = None
    conditions: list[dict[str, Any]] = Field(default_factory=list)
    target: dict[str, Any] | None = None
    effects: list[CombatEffectV2] = Field(default_factory=list)
    resource_rules: list[dict[str, Any]] = Field(default_factory=list)
    state_transitions: list[dict[str, Any]] = Field(default_factory=list)
    cooldown_seconds: float | None = Field(default=None, ge=0)
    charges: int | None = Field(default=None, ge=1)
    base_level: int = Field(default=1, ge=1, le=12)
    modes: dict[str, CombatSkillModeV2] = Field(default_factory=dict)
    level_scaling: dict[str, list[float]] = Field(default_factory=dict)
    source_details: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_slot_state(self) -> "CombatSkillV2":
        if self.status == "DEFINED" and not (self.name and self.name.strip()):
            raise ValueError("defined skills require a non-empty name")
        if self.status == "NO_SKILL" and any(
            (self.name, self.input_type, self.effects, self.resource_rules,
             self.state_transitions, self.modes, self.level_scaling)
        ):
            raise ValueError("NO_SKILL cannot contain an executable action")
        if self.status == "UNRESOLVED" and any(
            (self.effects, self.resource_rules, self.state_transitions, self.modes)
        ):
            raise ValueError("UNRESOLVED skills cannot contain executable effects")
        for effect_name, levels in self.level_scaling.items():
            if len(levels) != MAX_SKILL_LEVEL:
                raise ValueError(f"level_scaling.{effect_name} must contain levels 1–15")
        return self


class CombatIdentityV2(BaseModel):
    """Keep attribute, combat profession and team duty independent."""

    model_config = ConfigDict(extra="forbid")

    element: str = Field(min_length=1)
    combat_profession: str = Field(min_length=1)
    team_role: str = Field(min_length=1)


class CombatSkillKitAuthoringDesignV1(BaseModel):
    """Provenance and complete creative source for one formally saved design."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["combat-skillkit-authoring-design/1.0"] = (
        "combat-skillkit-authoring-design/1.0"
    )
    design_id: str = Field(min_length=1, max_length=128)
    project_id: str = Field(min_length=1, max_length=80)
    status: Literal["CANON_FINALIZED"] = "CANON_FINALIZED"
    source_authoring_draft_id: str = Field(min_length=1, max_length=128)
    source_authoring_revision: int = Field(ge=1)
    content_version: int = Field(ge=1)
    content_digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    finalized_at: str = Field(min_length=1, max_length=80)
    r_status: Literal["DEFINED", "NO_SKILL"]
    runtime_validation_status: Literal["NOT_RUN", "GAPS_UNVERIFIED"]
    mechanism_gap: bool
    mechanism_notes: list[str] = Field(default_factory=list, max_length=24)
    skill_ids: dict[str, str]
    authoring_snapshot: dict[str, Any]

    @model_validator(mode="after")
    def validate_skill_identity_map(self) -> "CombatSkillKitAuthoringDesignV1":
        # The R mapping identifies the optional slot; its NO_SKILL status means
        # no R action or combat behavior was created.
        expected_slots = set(ALL_SKILL_SLOTS)
        if set(self.skill_ids) != expected_slots:
            raise ValueError("formal authoring design requires a stable ID map for each skill slot")
        if any(not value.strip() for value in self.skill_ids.values()):
            raise ValueError("formal skill IDs cannot be empty")
        if len(set(self.skill_ids.values())) != len(self.skill_ids):
            raise ValueError("formal skill IDs must be unique")
        if self.authoring_snapshot.get("schema_version") != "combat_authoring_draft_v1":
            raise ValueError("formal authoring snapshot has an unsupported schema")
        return self


class CombatSkillKitAuthoringSourceV1(BaseModel):
    """Identify the finalized creative design used to compile this Runtime candidate."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["combat-authoring-runtime-source/1.0"] = (
        "combat-authoring-runtime-source/1.0"
    )
    authoring_draft_id: str = Field(min_length=1, max_length=128)
    authoring_draft_revision: int = Field(ge=1)
    source_revision: int = Field(ge=1)
    design_id: str = Field(min_length=1, max_length=128)
    content_version: int = Field(ge=1)
    content_digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class CombatSkillKitV2(BaseModel):
    """Complete character-level battle design saved independently of Canon."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["combat-skillkit/2.0"] = COMBAT_SKILLKIT_V2
    character_id: str = Field(min_length=1)
    display_name: str = Field(min_length=1)
    design_version: str = Field(min_length=1)
    source_world: str = Field(min_length=1)
    source_fingerprint: str = Field(min_length=1)
    combat_identity: CombatIdentityV2
    skills: dict[str, CombatSkillV2]
    resources: list[dict[str, Any]] = Field(default_factory=list)
    states: list[dict[str, Any]] = Field(default_factory=list)
    triggers: list[dict[str, Any]] = Field(default_factory=list)
    timelines: list[dict[str, Any]] = Field(default_factory=list)
    level_scaling: dict[str, Any] = Field(default_factory=dict)
    constellations: list[dict[str, Any]] = Field(default_factory=list)
    team_synergy: dict[str, Any] = Field(default_factory=dict)
    authoring_design: CombatSkillKitAuthoringDesignV1 | None = None
    # COMPAT: authoring_design is a legacy Canon projection. New compiled kits
    # link to the SQLite Authoring Draft without embedding or replacing it.
    authoring_source: CombatSkillKitAuthoringSourceV1 | None = None
    # COMPAT: existing saved kits explicitly retain their historical executor;
    # new compiler output selects generic and cannot activate legacy by a name.
    execution_backend: Literal["legacy", "generic"] = "legacy"
    mechanic_program: MechanicProgramV1 | None = None
    validation_metadata: dict[str, Any] = Field(
        default_factory=lambda: {"review_state": "REVIEW_REQUIRED", "findings": []}
    )

    @field_validator("skills")
    @classmethod
    def validate_skill_slots(cls, value: dict[str, CombatSkillV2]) -> dict[str, CombatSkillV2]:
        unknown = set(value) - set(ALL_SKILL_SLOTS)
        missing = set(REQUIRED_SKILL_SLOTS) - set(value)
        if unknown:
            raise ValueError(f"unknown skill slots: {', '.join(sorted(unknown))}")
        if missing:
            raise ValueError(f"missing required skill slots: {', '.join(sorted(missing))}")
        if "r" not in value:
            value["r"] = CombatSkillV2(status="NO_SKILL")
        return value

    @field_validator("constellations")
    @classmethod
    def validate_constellation_axis_modifiers(
        cls,
        value: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """Reject Q timing and axis modifiers without a typed simulator consumer."""

        for index, constellation in enumerate(value):
            modifiers = constellation.get("combat_modifiers")
            if modifiers is None:
                continue
            if not isinstance(modifiers, dict) or set(modifiers) - {"q", "axis", "generic_mechanics"}:
                raise ValueError(
                    f"constellations[{index}].combat_modifiers contains unsupported consumers"
                )
            q_modifiers = modifiers.get("q", {})
            if not isinstance(q_modifiers, dict) or set(q_modifiers) - {"modes"}:
                raise ValueError(
                    f"constellations[{index}].combat_modifiers.q must contain only modes"
                )
            mode_modifiers = q_modifiers.get("modes", {})
            if not isinstance(mode_modifiers, dict):
                raise ValueError(
                    f"constellations[{index}].combat_modifiers.q.modes must be an object"
                )
            for mode_name, settings in mode_modifiers.items():
                field_path = (
                    f"constellations[{index}].combat_modifiers.q.modes.{mode_name}"
                )
                if not isinstance(settings, dict) or set(settings) - AXIS_MODE_MODIFIER_FIELDS:
                    raise ValueError(f"{field_path} contains unsupported timing fields")
                for field_name, number in settings.items():
                    if (
                        isinstance(number, bool)
                        or not isinstance(number, (int, float))
                        or not isfinite(number)
                        or number < 0
                    ):
                        raise ValueError(f"{field_path}.{field_name} must be a finite non-negative number")
            axis_modifiers = modifiers.get("axis", {})
            if not isinstance(axis_modifiers, dict) or set(axis_modifiers) - {
                "target_reassignment_on_target_invalidated", "followup_damage"
            }:
                raise ValueError(f"constellations[{index}].combat_modifiers.axis is invalid")
            if "target_reassignment_on_target_invalidated" in axis_modifiers and not isinstance(
                axis_modifiers["target_reassignment_on_target_invalidated"], bool
            ):
                raise ValueError("axis target reassignment must be an explicit boolean")
            followup = axis_modifiers.get("followup_damage")
            if followup is not None:
                allowed = {
                    "source_multiplier_key", "ratio", "condition", "maximum_triggers_per_axis"
                }
                if not isinstance(followup, dict) or set(followup) != allowed:
                    raise ValueError("axis follow-up damage contract is incomplete")
                ratio = followup.get("ratio")
                if (
                    not isinstance(followup.get("source_multiplier_key"), str)
                    or followup.get("condition") != "legal_reaction_and_second_beat"
                    or followup.get("maximum_triggers_per_axis") != 1
                    or isinstance(ratio, bool)
                    or not isinstance(ratio, (int, float))
                    or not isfinite(ratio)
                    or ratio <= 0
                    or ratio > 2
                ):
                    raise ValueError("axis follow-up damage values are invalid")
            generic = modifiers.get("generic_mechanics")
            if generic is not None and (
                not isinstance(generic, dict)
                or set(generic) != {"schema_version", "modifier_ids", "execution_status"}
                or generic.get("schema_version") != "generic_mechanic_constellation_modifiers/1.0"
                or generic.get("execution_status") != "STRUCTURED_AND_CONSUMED"
                or not isinstance(generic.get("modifier_ids"), list)
                or not generic.get("modifier_ids")
                or any(not isinstance(item, str) or not item for item in generic["modifier_ids"])
                or len(set(generic["modifier_ids"])) != len(generic["modifier_ids"])
            ):
                raise ValueError("generic mechanic constellation modifiers are invalid")
        return value

    @model_validator(mode="after")
    def validate_constellation_modes(self) -> "CombatSkillKitV2":
        q_skill = self.skills.get("q")
        known_modes = set(q_skill.modes) if q_skill is not None else set()
        for index, constellation in enumerate(self.constellations):
            modifiers = constellation.get("combat_modifiers")
            generic = modifiers.get("generic_mechanics") if isinstance(modifiers, dict) else None
            if generic is not None:
                if self.mechanic_program is None:
                    raise ValueError("generic constellation modifiers require a compiled mechanic program")
                expected = {
                    item.modifier_id
                    for item in self.mechanic_program.constellation_modifiers
                    if item.constellation_id == constellation.get("id")
                }
                if set(generic["modifier_ids"]) != expected:
                    raise ValueError("generic constellation modifier references do not match the compiled program")
            q_modifiers = modifiers.get("q") if isinstance(modifiers, dict) else None
            mode_modifiers = q_modifiers.get("modes") if isinstance(q_modifiers, dict) else None
            if isinstance(mode_modifiers, dict):
                unknown = set(mode_modifiers) - known_modes
                if unknown:
                    raise ValueError(
                        f"constellations[{index}].combat_modifiers.q.modes references an unknown Q mode"
                    )
        if self.mechanic_program is not None:
            if self.mechanic_program.owner_actor_id != self.character_id:
                raise ValueError("mechanic program owner must match the SkillKit character")
            reported_ids = {
                modifier_id
                for constellation in self.constellations
                for modifier_id in (
                    constellation.get("combat_modifiers", {}).get("generic_mechanics", {}).get("modifier_ids", [])
                    if isinstance(constellation.get("combat_modifiers"), dict)
                    else []
                )
            }
            declared_ids = {
                item.modifier_id for item in self.mechanic_program.constellation_modifiers
            }
            if reported_ids != declared_ids:
                raise ValueError("compiled generic constellation modifier records are incomplete")
        return self

