"""Isolated Stage B planning, with a Fake transport and an opt-in live B1 route.

The production app does not install these routes. The isolated API reuses the
Run worker, transport ledger and typed IR with scratch SQLite.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
from collections import defaultdict
from contextlib import asynccontextmanager, closing
from copy import deepcopy
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from tempfile import gettempdir
from threading import Lock
from types import SimpleNamespace
from typing import Annotated, Any, Callable, Literal, Mapping
from uuid import uuid4

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError, model_validator

# The prototype provides the source-checkout import bootstrap for this adapter.
from scripts.prototype_combat_stage_b import (
    STAGE_A_RUN,
    _actions,
    plan_stage_b,
    project_blueprint,
    validate_joint,
)

# isort: split
from agents.live_llm import LiveLLMAdapter
from agents.model_factory import LiveLLMSettings
from agents.openai_provider import OpenAIChatClient
from agents.provider_profiles import (
    DEEPSEEK_OFFICIAL_MODEL_ID,
    DEEPSEEK_OFFICIAL_PROVIDER_ID,
    DEEPSEEK_STAGE_B_EXPERIMENT_OPERATION,
    DEEPSEEK_V4_PRO_MODEL_ID,
)
from agents.provider_protocol import negotiate_response_contract
from agents.reliability import default_invocation_context
from agents.response_contracts import response_contract_for
from character_intelligence.combat_skillkit_creative_ir import (
    ALL_SKILL_SLOTS,
    COMBAT_SKILLKIT_CONCEPT_IR_V2,
    COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
    REQUIRED_SKILL_SLOTS,
    CombatSkillKitConceptIRV2,
    CombatSkillKitMechanicIntentIRV1,
    CombatSkillKitNumericIRV2,
    CreativeIRValidationError,
    ResourceReferenceIRV1,
    SkillMechanicIntentIRV1,
    SkillModeIntentIRV1,
    SkillTimingIntentIRV1,
    StateApplyActionIntentIRV1,
    StateClearActionIntentIRV1,
    StateConsumeActionIntentIRV1,
    StateReferenceIRV1,
    _validate_confirmed_identity,
    compile_creative_ir_to_skillkit_v2,
    normalize_stage_b_response_v2,
    stage_b_intent_combinations,
    stage_b_mechanic_intent_contract,
    stage_b_q_axis_binding_issues,
)
from character_intelligence.combat_skillkit_mechanism_intent import (
    COMBAT_SKILLKIT_MECHANISM_INTENT_V2,
    CombatSkillKitMechanismIntentV2,
)
from combat_semantics.mechanic_ir import MechanicProgramProposalV1
from combat_semantics.mechanic_verification import scenario_evidence, verify_mechanism
from persistence import PersistenceUnitOfWork
from web.errors import WebApplicationError
from web.local_access import require_loopback_request
from web.mappers.character_generation import to_error_response
from web.services.combat_designer import (
    _PRODUCT_WORKBENCH_SCOPE,
    _V6_STAGE_B_ONLY_SCOPE,
    CombatSkillKitDesignerApplication,
    _content_sha256,
    _get_generation_run,
    _provider_transport_budget_projection,
    _replay_mechanism_scenario,
    _request_error,
    _safe_validation_field_errors,
    _stage_invocation_audit,
    _StagedGenerationFailure,
)
from web.services.llm_provider_settings import (
    LLMProviderSettingsError,
    WindowsDPAPISecretProtector,
)
from web.services.stage_response_artifacts import (
    StageResponseArtifactError,
    StageResponseArtifactStore,
)

# The diagnostic and revision implementation stays shared with the offline
# prototype; this module only binds it to the isolated Run and revision ledger.

RUNS_PATH = "/api/combat-designer/experiments/stage-b-decomposition/runs"
B1_EXPERIMENT_PATH = "/api/combat-designer/experiments/stage-b-decomposition/b1"
_AUDIT_STAGE = "stage_b_decomposition"
_MECHANIC_STAGE = "skill_mechanics"
_B1_ONLY_SCOPE = "v6_stage_b_lightweight_b1_only"
_LIVE_B1_SCOPE = "v6_stage_b_live_b1_experiment"
_MECHANISM_INTENT_B1_SCOPE = "v6_stage_b_mechanism_intent_b1_experiment"
_B1_MODELS = frozenset({DEEPSEEK_OFFICIAL_MODEL_ID, DEEPSEEK_V4_PRO_MODEL_ID})
_B1_SOURCE_RUN = STAGE_A_RUN
_ECHO_REFERENCE_STAGE_A_SHA256 = "d4268188d4a5b41c8a3269a1113ffb44d37bba87f83229b77825c23ddbcf2b3e"
_ECHO_FOLDBACK_GAP = "delayed_foldback"
_ECHO_SPLIT_GAP = "independent_split_projectile"
_ECHO_WAIT_GAP = "wait_for_enemy_cluster"
_B2_SCHEMA_VERSION = "combat_skillkit_dependency_group_v1"
_GROUP_SKILLS = TypeAdapter(dict[str, SkillMechanicIntentIRV1])
_MECHANIC_PROGRAM = TypeAdapter(MechanicProgramProposalV1)

_B1_SYSTEM_CONTRACT = """你负责 Combat Designer V6 的 B1 跨技能依赖规划。
唯一输出必须符合 combat_skillkit_dependency_plan_v1 和请求中的 b1_schema。
只规划技能职责、输入类型、激活成本的结构要求、共享 Resource/State、事件先后、Support 协同、Runtime GAP、Stage A 操作分支与必要模式前提。
不可生成完整 SkillKit、技能动作列表、伤害数值、技能最终描述、Stage C 数值或额外根字段。不要把 Runtime GAP 改成普通伤害。
只根据 user payload 中冻结的角色/Canon 上下文与 confirmed_stage_a 规划；不得创造 Runtime event。timing_intent 必须来自 allowed_dependency_events。
events 按 kind 选择 b1_schema 中的对象结构。slot 是事件归属；只有 reactive_damage 填 source_skill_slots、source_mode_id 或 consume_state，且必须引用一个声明的 State。模式事件同时填写已声明的 mode_name、mode_condition 和对应时窗字段。
resource_bindings 是冻结的生产和消费权限。每个资源事件都必须列入相应 resource_paths，技能归属不可转交。decision_branches 使用 Stage A 的原始 choice_action，给出沿 event_order 相连、直达收益的 event_path；依赖时窗时必须绑定路径中的 window_state_id。查看 stage_a_plan_requirements 中该构思的专属约束。
State lifecycle 只能是 timed/persistent 且 expires_on_intent=null，或 event_bound 且 expires_on_intent 为明确合法时机。State 必须先创建再读取/消费，不能同事件创建并读取。
Support 的 input_type 必须是 support_switch。E 和 Q 必须明确 activation_cost_mode；FREE 不得同时要求 cooldown、charges 或 activation Resource 消耗。Q 排轴奖励必须先有合法 activation/create_if_marked_target_exists 启动路径及所需时窗。
字段长度以 b1_schema 和现有 Typed 契约为准；不得靠截断机制文字通过校验。"""

_MECHANISM_INTENT_B1_SYSTEM_CONTRACT = """你负责 Combat Designer V6 的机制意图规划。
只输出一个符合 combat_skillkit_mechanism_intent_v2 的 JSON 对象，并遵守附带的 Schema。
规划各技能职责、具体效果、State 生命周期、触发时点和玩家操作路径；只补充未冻结的语义。
`frozen_bindings` 是 Stage A 的权威关系表。资源效果必须引用对应 `resource_ref`，不得重建 resource_id、改变 producer/consumer slot 或转移职责。已确认选择用 `choice_ref` 引用，不能增加、删除、改写或合并选择。Stage A Feature 用 `feature_ref` 引用，不要输出或改写 feature_id。使用 Stage A 队伍协同约束时，通过 `team_synergy_ref` 引用，不得替换其触发、效果或限制。已确认的 Runtime 缺口用 `gap_ref` 引用；新发现的缺口才填写 gap 描述。
`state_ref` 只引用本响应 states 中的 state_ref。Resource 操作必须填写 resource_ref 且不得填写 state_ref；open/consume/clear/react 必须填写 state_ref；strike、assist、observe 不允许填写 State 引用。每个 effect_ref 是本响应内的临时语义引用，只供 choices[*].steps 引用，不是 Runtime Event ID。步骤按 effect_ref 排列，不能复制或改写事件字段。feature_refs 与 team_synergy_refs 在同一 effect 内不得重复；不同 effect 可以引用同一个 Stage A 绑定。
roles 含六个槽位，未配置的 R 用 null，E/Q 需填写 cost；每个 effect 填作用对象 recipient。Support 的协同说明 collaboration 和具体 benefit，可为保护、控制或资源协同。每个 choice 必须同时引用同一 frozen_bindings.choices 项的 choice_ref 与 opportunity_cost_ref；该引用固定 Stage A 原始机会成本。risk.consequence 可补充新的风险细节，但不能替代、取消或挪用该冻结代价。
State 必须先创建再读取/消费。timed State 的数值留给 Stage C；没有足够信息确定失效或事件顺序时，保留为待决。缺少时点时显式写 when=null，该效果不会生成事件，并返回 NEEDS_DECISION。
独立弹道、折返、穿越、聚敌和追踪若无 Runtime 路径，保留原触发、目标与收益，并引用已知 gap_ref 或给出新 gap。不得改成普通伤害或伪装成可执行事件。
不要生成 Runtime Event ID、事件图、Typed Action、完整技能列表、伤害参数、Stage C 数值或额外根字段。"""

_B2_SYSTEM_CONTRACT = """你负责 Combat Designer V6 的 B2 单组技能机制生成。
只按 group_schema 的 oneOf 选择一个输出：要么生成 user payload 的 slots 中列出的技能组，要么用 plan_revision_required 分支报告 B1 规划冲突。不得输出其他技能、schema_version、states 或未授权的根字段。
每个技能必须遵守 typed_action_contract、frozen_bindings、group_plan 和角色/Stage A 上下文。共享 Resource、State、input_type、activation_cost_mode、必要数值字段、已规划模式及事件顺序不可静默改变；若计划无法成立，保留原始设计并报告当前组冲突，不得覆盖计划。
FREE 不得与 cooldown、charges 或 activation Resource 消耗并存；Support 必须保持 support_switch 并使用合法支援切入事件。Q 轴模式只可使用已规划模式、合法启动动作和所需时窗。
若 B1 冻结约束彼此冲突，或本组无法在不改变冻结绑定的前提下合法表达，请输出 plan_revision_required，其中填写简明 reason 与相关 field_paths；服务端将记录 PLAN_REVISION_REQUIRED 并停止。Runtime 暂不支持的创意应保留为 Runtime GAP，不应因此请求修改一个自洽的 B1 计划。不得新增 Resource/State。
仅当 group_schema 明确包含 mechanic_program、dynamic_resource_scaling_version、mechanism_notes 时才输出这些全局字段。mechanism_notes 只补充 existing_mechanism_notes 未包含的说明，不能重写或省略已有 GAP 设计意图；数量不得超过 mechanism_notes_remaining。Mechanic Program 中无法执行的创意保持为 capability_gaps。"""


def read_stage_a_reference(snapshot: Path, run_id: str = _B1_SOURCE_RUN) -> dict[str, Any]:
    """Read only the saved Stage A fields from a named backup snapshot."""
    if run_id != _B1_SOURCE_RUN:
        raise ValueError("The isolated B1 experiment is bound to the confirmed Stage A Run.")
    snapshot = snapshot.resolve(strict=True)
    if snapshot.parent.name != "backups" or not snapshot.name.startswith("studio-"):
        raise ValueError("The Stage A reference must be a named Studio backup.")
    if not snapshot.is_file():
        raise ValueError("The Stage A reference backup is not a regular file.")

    with closing(sqlite3.connect(snapshot.as_uri() + "?mode=ro&immutable=1", uri=True)) as connection:
        connection.row_factory = sqlite3.Row
        row = connection.execute(
            """
            SELECT run_id, revision, character_id, brief, source_fingerprint, provider, model,
                   status, current_stage, stage_status_json, core_proposal_json,
                   pipeline_version, character_context_json, base_kit_json
            FROM combat_skillkit_generation_runs WHERE run_id=?
            """,
            (run_id,),
        ).fetchone()
    if row is None:
        raise ValueError("The Stage A Run is absent from the supplied backup.")

    stage_status = json.loads(row["stage_status_json"])
    if (
        row["status"] != "FAILED"
        or row["current_stage"] != _MECHANIC_STAGE
        or row["pipeline_version"] != 6
        or stage_status.get("core_concept") != "SUCCEEDED"
    ):
        raise ValueError("The backup Run is not a completed V6 Stage A source.")
    if (row["provider"], row["model"]) != (
        DEEPSEEK_OFFICIAL_PROVIDER_ID,
        DEEPSEEK_OFFICIAL_MODEL_ID,
    ):
        raise ValueError("The Stage A source route is not the verified DeepSeek Flash Run.")

    concept = CombatSkillKitConceptIRV2.model_validate_json(row["core_proposal_json"])
    character_context = json.loads(row["character_context_json"])
    base_kit = json.loads(row["base_kit_json"])
    if not isinstance(character_context, dict) or not isinstance(base_kit, dict):
        raise ValueError("The Stage A Run does not contain a usable frozen context.")
    return {
        "run_id": row["run_id"],
        "revision": row["revision"],
        "character_id": row["character_id"],
        "brief": row["brief"],
        "source_fingerprint": row["source_fingerprint"],
        "provider": row["provider"],
        "model": row["model"],
        "concept": concept,
        "character_context": character_context,
        "base_kit": base_kit,
        "stage_a_sha256": _content_sha256(concept.model_dump(mode="json")),
        "context_sha256": _content_sha256(
            {"character_context": character_context, "base_kit": base_kit}
        ),
        "backup_name": snapshot.name,
    }


def make_b1_live_provider_resolver(provider_settings_service) -> Callable[[str], Any]:
    """Reuse the current secret-safe Provider settings for the selected model."""

    def resolve(model_id: str):
        if model_id == DEEPSEEK_OFFICIAL_MODEL_ID:
            return provider_settings_service.resolve_for_live(operation="skill_generation")
        if model_id == DEEPSEEK_V4_PRO_MODEL_ID:
            return provider_settings_service.resolve_for_skill_generation_experiment(model_id)
        raise ValueError("The isolated B1 experiment model is not allowlisted.")

    return resolve


def _validate_b1_live_provider_configuration(configuration: Any, model_id: str) -> None:
    """Bind the two explicit B1 models to their existing official operations."""
    route = getattr(configuration, "route", None)
    expected_operation = (
        DEEPSEEK_STAGE_B_EXPERIMENT_OPERATION
        if model_id == DEEPSEEK_V4_PRO_MODEL_ID
        else "skill_generation"
    )
    if (
        route is None
        or route.provider_id != DEEPSEEK_OFFICIAL_PROVIDER_ID
        or route.model_id != model_id
        or route.operation != expected_operation
        or not isinstance(getattr(configuration, "api_key", None), str)
        or not configuration.api_key
    ):
        raise WebApplicationError(
            "LLM_PROVIDER_CONFIGURATION_INVALID",
            "Stage B1 实验配置与所选 DeepSeek 官方模型不匹配。",
            status_code=503,
            stage="ai_configuration",
            retryable=False,
        )


def _make_live_b1_adapter(configuration: Any) -> _GroupedAdapter:
    """Build the normal LiveLLM adapter with one transport attempt and B1 schema."""
    route = configuration.route
    environment = dict(os.environ)
    environment["NPC_LLM_MAX_RETRIES"] = "0"
    # The official profile owns URL and response capabilities; unrelated generic
    # environment overrides must not change the controlled model comparison.
    environment.pop("NPC_LLM_BASE_URL", None)
    environment.pop("NPC_LLM_TRANSPORT", None)
    environment.pop("NPC_LLM_STRUCTURED_OUTPUT", None)
    settings = LiveLLMSettings.from_environment(
        environment,
        operation=route.operation,
        runtime_route=route,
        api_key_override=configuration.api_key,
    )
    client = OpenAIChatClient(
        api_key=settings.api_key,
        provider=settings.provider,
        base_url=settings.base_url,
        timeout_seconds=settings.timeout_seconds,
        request_options=settings.profile.provider_options,
    )
    return _GroupedAdapter(
        client,
        provider=settings.provider,
        model=settings.model,
        profile=settings.profile,
        route=settings.route,
        timeout_seconds=settings.timeout_seconds,
        max_retries=0,
    )


class _B1ExperimentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    reuse_core_from_run_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    stage_b_model_experiment: Literal["deepseek-flash", "deepseek-v4-pro"]
    stop_after_stage: Literal["B1"]
    enable_live_provider: bool
    b1_output_mode: Literal["dependency_plan", "mechanism_intent"] = "dependency_plan"

    @model_validator(mode="after")
    def require_explicit_live_provider(self) -> "_B1ExperimentRequest":
        if not self.enable_live_provider:
            raise ValueError("The B1 live experiment must be explicitly enabled.")
        return self


_PLAN_SLOT = Literal["basic_attack", "passive", "e", "q", "support", "r"]
_PLAN_ROLE = Literal[
    "setup", "build", "payoff", "bridge", "follow_up", "support", "utility", "defense", "control", "resource"
]
_PLAN_EVENT_ID = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{1,40}$", max_length=41)]
_Q_AXIS_TIMING_FIELDS = {
    "first_axis_beat": ("axis_duration_seconds",),
    "second_axis_beat": ("axis_duration_seconds", "maximum_gap_after_first_beat_seconds"),
}
_ACTIVATION_FIELDS_BY_COST = {
    "COOLDOWN": ["cooldown_seconds"],
    "CHARGES": ["charges"],
    "RESOURCE": [],
    "FREE": [],
    None: [],
}
_B1_SCHEMA_VERSION = "combat_skillkit_dependency_plan_v1"


class _B1Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


_PLAN_INPUT_TYPE = SkillMechanicIntentIRV1.model_fields["input_type"].annotation
_PLAN_ACTIVATION_COST_MODE = SkillMechanicIntentIRV1.model_fields[
    "activation_cost_mode"
].annotation
_PLAN_ACTIVATION_NUMERIC_FIELDS = SkillMechanicIntentIRV1.model_fields[
    "numeric_fields"
].annotation
_PLAN_MODE_NUMERIC_FIELDS = SkillModeIntentIRV1.model_fields["numeric_fields"].annotation
_PLAN_STATE_APPLY_OPERATION = StateApplyActionIntentIRV1.model_fields["state_operation"].annotation
_PLAN_STATE_CONSUME_OPERATION = StateConsumeActionIntentIRV1.model_fields["state_operation"].annotation
_PLAN_STATE_CLEAR_OPERATION = StateClearActionIntentIRV1.model_fields["state_operation"].annotation


class _B1ModeConstraint(_B1Model):
    name: str = Field(min_length=1, max_length=24)
    condition: str = Field(min_length=1, max_length=80)
    required_numeric_fields: _PLAN_MODE_NUMERIC_FIELDS = Field(default_factory=list, max_length=5)


class _B1SkillRole(_B1Model):
    status: Literal["DEFINED", "NO_SKILL"]
    role_in_loop: _PLAN_ROLE | None
    duty: str = Field(max_length=64)
    input_type: _PLAN_INPUT_TYPE
    activation_cost_mode: _PLAN_ACTIVATION_COST_MODE
    activation_numeric_fields: _PLAN_ACTIVATION_NUMERIC_FIELDS = Field(default_factory=list, max_length=3)
    mode_constraints: list[_B1ModeConstraint] = Field(default_factory=list, max_length=2)
    constraints: list[str] = Field(default_factory=list, max_length=6)


class _B1EventBase(_B1Model):
    """Dependency metadata shared by mapped events and unresolved design effects."""

    event_id: _PLAN_EVENT_ID
    slot: _PLAN_SLOT
    timing_intent: SkillTimingIntentIRV1 | None
    trigger_text: str = Field(min_length=1, max_length=64)
    reference: None = None
    target: Literal[
        "self", "enemy", "selected_enemy", "all_enemies", "ally", "next_ally", "team", "partner"
    ]
    state_operation: None = None
    mode_name: str | None = Field(default=None, min_length=1, max_length=24)
    mode_condition: str | None = Field(default=None, min_length=1, max_length=80)
    mode_numeric_fields: _PLAN_MODE_NUMERIC_FIELDS = Field(default_factory=list, max_length=5)
    runtime_gap_id: _PLAN_EVENT_ID | None = None

    @model_validator(mode="after")
    def validate_event_shape(self) -> "_B1EventBase":
        if (self.mode_name is None) != (self.mode_condition is None):
            raise ValueError("mode_name and mode_condition must be supplied together")
        if self.mode_name is None and self.mode_numeric_fields:
            raise ValueError("mode_numeric_fields require a mode")
        if (self.timing_intent is None) != (self.runtime_gap_id is not None):
            raise ValueError("unmapped planned events require a Runtime GAP reference")
        return self


class _B1UnboundEvent(_B1EventBase):
    kind: Literal["heal", "shield", "team_followup", "interrupt", "trigger"]


class _B1DamageEvent(_B1EventBase):
    kind: Literal["damage"]
    reference: StateReferenceIRV1 | None = None


class _B1ResourceEvent(_B1EventBase):
    kind: Literal["resource_gain", "resource_spend"]
    reference: ResourceReferenceIRV1


class _B1StateApplyEvent(_B1EventBase):
    kind: Literal["state_apply"]
    reference: StateReferenceIRV1
    state_operation: _PLAN_STATE_APPLY_OPERATION


class _B1StateConsumeEvent(_B1EventBase):
    kind: Literal["state_consume"]
    reference: StateReferenceIRV1
    state_operation: _PLAN_STATE_CONSUME_OPERATION


class _B1StateClearEvent(_B1EventBase):
    kind: Literal["state_clear"]
    reference: StateReferenceIRV1
    state_operation: _PLAN_STATE_CLEAR_OPERATION


class _B1ReactiveDamageEvent(_B1EventBase):
    kind: Literal["reactive_damage"]
    timing_intent: Literal["direct_hit"]
    reference: StateReferenceIRV1
    runtime_gap_id: None = None
    mode_name: None = None
    mode_condition: None = None
    source_skill_slots: list[_PLAN_SLOT] = Field(min_length=1, max_length=6)
    source_mode_id: str | None = Field(default=None, min_length=1, max_length=24)
    consume_state: bool = True


_B1Event = Annotated[
    _B1UnboundEvent | _B1DamageEvent | _B1ResourceEvent | _B1StateApplyEvent
    | _B1StateConsumeEvent | _B1StateClearEvent | _B1ReactiveDamageEvent,
    Field(discriminator="kind"),
]


class _B1ResourcePath(_B1Model):
    resource_id: str = Field(min_length=2, max_length=64)
    producer_event_ids: list[str] = Field(default_factory=list, max_length=6)
    consumer_event_ids: list[str] = Field(default_factory=list, max_length=6)


class _B1StatePath(_B1Model):
    state_id: str = Field(min_length=2, max_length=40)
    name: str = Field(min_length=1, max_length=24)
    purpose: str = Field(min_length=1, max_length=80)
    lifecycle: Literal["timed", "persistent", "event_bound"]
    expires_on_intent: SkillTimingIntentIRV1 | None = None
    creator_event_ids: list[str] = Field(min_length=1, max_length=6)
    reader_event_ids: list[str] = Field(default_factory=list, max_length=6)
    consumer_event_ids: list[str] = Field(default_factory=list, max_length=6)
    reactive_event_ids: list[str] = Field(default_factory=list, max_length=6)

    @model_validator(mode="after")
    def validate_lifecycle_expiry(self) -> "_B1StatePath":
        if self.lifecycle == "event_bound" and self.expires_on_intent is None:
            raise ValueError("event_bound State requires expires_on_intent")
        if self.lifecycle != "event_bound" and self.expires_on_intent is not None:
            raise ValueError("timed and persistent State cannot declare expires_on_intent")
        return self


class _B1EventOrder(_B1Model):
    before_event_id: str
    after_event_id: str


class _B1SupportRelation(_B1Model):
    event_id: str
    related_skill_slot: _PLAN_SLOT | None = None
    coordination: str = Field(min_length=1, max_length=100)
    expected_benefit: str = Field(min_length=1, max_length=120)


class _B1RuntimeGap(_B1Model):
    gap_id: str = Field(pattern=r"^[a-z][a-z0-9_]{1,40}$", max_length=41)
    event_id: str
    design_intent: str = Field(min_length=1, max_length=120)
    missing_capability: str = Field(min_length=1, max_length=120)


class _B1DecisionBranch(_B1Model):
    choice_action: str = Field(min_length=1, max_length=60)
    operational_path: str = Field(min_length=1, max_length=120)
    skill_slots: list[_PLAN_SLOT] = Field(min_length=1, max_length=6)
    expected_battle_benefit: str = Field(min_length=1, max_length=120)
    event_path: list[_PLAN_EVENT_ID] = Field(
        min_length=1, max_length=12,
        description="按 event_order 相连的事件 ID，最后一项是收益事件或登记了 GAP 的提案事件。",
    )
    window_state_id: str | None = Field(
        default=None, min_length=2, max_length=40,
        description="该操作依赖的有失效边界的 State ID。路径包含创建和其后的使用。",
    )


class _B1FeatureConstraint(_B1Model):
    feature_id: str = Field(min_length=1, max_length=64)
    skill_slots: list[_PLAN_SLOT] = Field(min_length=1, max_length=6)
    preservation_rule: str = Field(min_length=1, max_length=120)


class _B2PlanRevision(_B1Model):
    reason: str = Field(min_length=1, max_length=240)
    field_paths: list[str] = Field(min_length=1, max_length=12)

    @model_validator(mode="after")
    def validate_field_paths(self) -> "_B2PlanRevision":
        if any(not path.strip() or len(path) > 160 for path in self.field_paths):
            raise ValueError("plan revision field paths must be non-empty and bounded")
        if len(set(self.field_paths)) != len(self.field_paths):
            raise ValueError("plan revision field paths must be unique")
        return self


class _B1DependencyPlan(_B1Model):
    schema_version: Literal["combat_skillkit_dependency_plan_v1"] = _B1_SCHEMA_VERSION
    skill_roles: dict[_PLAN_SLOT, _B1SkillRole] = Field(min_length=6, max_length=6)
    events: list[_B1Event] = Field(default_factory=list, max_length=36)
    resource_paths: list[_B1ResourcePath] = Field(default_factory=list, max_length=2)
    states: list[_B1StatePath] = Field(default_factory=list, max_length=6)
    event_order: list[_B1EventOrder] = Field(default_factory=list, max_length=36)
    support_relations: list[_B1SupportRelation] = Field(default_factory=list, max_length=6)
    runtime_gaps: list[_B1RuntimeGap] = Field(default_factory=list, max_length=18)
    decision_branches: list[_B1DecisionBranch] = Field(default_factory=list, max_length=3)
    feature_constraints: list[_B1FeatureConstraint] = Field(default_factory=list, max_length=8)

    @model_validator(mode="after")
    def validate_plan_references(self) -> "_B1DependencyPlan":
        if set(self.skill_roles) != set(ALL_SKILL_SLOTS):
            raise ValueError("B1 must describe all skill slots and the optional R decision")
        if any(self.skill_roles[slot].status != "DEFINED" for slot in REQUIRED_SKILL_SLOTS):
            raise ValueError("B1 must keep all required skill slots defined")
        for slot, role in self.skill_roles.items():
            if role.status == "NO_SKILL":
                if any(
                    (
                        role.role_in_loop,
                        role.duty,
                        role.input_type,
                        role.activation_cost_mode,
                        role.activation_numeric_fields,
                        role.mode_constraints,
                    )
                ):
                    raise ValueError("NO_SKILL cannot declare skill structure")
                continue
            if role.input_type is None:
                raise ValueError("defined skills require an input_type")
            if slot == "support" and role.input_type != "support_switch":
                raise ValueError("Support input_type must be support_switch")
            if slot in {"e", "q"} and role.activation_cost_mode is None:
                raise ValueError("E and Q require an explicit activation_cost_mode")
            if len({mode.name for mode in role.mode_constraints}) != len(role.mode_constraints):
                raise ValueError("skill mode constraint names must be unique")
            expected_cost_fields = _ACTIVATION_FIELDS_BY_COST[role.activation_cost_mode]
            if role.activation_numeric_fields != expected_cost_fields:
                raise ValueError("activation_numeric_fields must state only cost prerequisites")
        if self.skill_roles["r"].status == "NO_SKILL":
            if self.skill_roles["r"].role_in_loop is not None or self.skill_roles["r"].duty:
                raise ValueError("NO_SKILL R cannot declare a role or duty")
        elif self.skill_roles["r"].role_in_loop is None or not self.skill_roles["r"].duty:
            raise ValueError("DEFINED R requires a role and duty")

        event_ids = [event.event_id for event in self.events]
        gap_ids = [gap.gap_id for gap in self.runtime_gaps]
        if len(set(event_ids)) != len(event_ids) or len(set(gap_ids)) != len(gap_ids):
            raise ValueError("B1 event and Runtime GAP identifiers must be unique")
        event_by_id = {event.event_id: event for event in self.events}
        gap_by_id = {gap.gap_id: gap for gap in self.runtime_gaps}
        for event in self.events:
            if event.slot not in self.skill_roles or self.skill_roles[event.slot].status != "DEFINED":
                raise ValueError("planned events must belong to a defined skill")
            if event.mode_name is not None:
                mode = next(
                    (
                        item
                        for item in self.skill_roles[event.slot].mode_constraints
                        if item.name == event.mode_name
                    ),
                    None,
                )
                if mode is None or mode.condition != event.mode_condition:
                    raise ValueError("planned mode events must match a frozen mode constraint")
                if set(event.mode_numeric_fields) != set(mode.required_numeric_fields):
                    raise ValueError("mode event numeric fields must match the frozen mode constraint")
            if event.runtime_gap_id is not None:
                gap = gap_by_id.get(event.runtime_gap_id)
                if gap is None or gap.event_id != event.event_id:
                    raise ValueError("unmapped events must point to their declared Runtime GAP")
        for slot, role in self.skill_roles.items():
            activation_spend = any(
                event.slot == slot
                and event.kind == "resource_spend"
                and event.timing_intent == "activation"
                for event in self.events
            )
            if role.activation_cost_mode == "RESOURCE" and not activation_spend:
                raise ValueError("RESOURCE activation requires an activation spend event")
            if activation_spend and role.activation_cost_mode == "FREE":
                raise ValueError("FREE activation cannot declare an activation Resource spend")
        q_axis_events = [
            event
            for event in self.events
            if event.slot == "q"
            and event.kind == "damage"
            and event.timing_intent in _Q_AXIS_TIMING_FIELDS
        ]
        for event in q_axis_events:
            activation_start = any(
                start.slot == "q"
                and start.kind == "state_apply"
                and start.state_operation == "create_if_marked_target_exists"
                and start.timing_intent == "activation"
                and start.mode_name in (None, event.mode_name)
                for start in self.events
            )
            missing = []
            if event.mode_name is None:
                missing.append("mode")
            if not activation_start:
                missing.append("activation/create_if_marked_target_exists")
            missing.extend(
                field for field in _Q_AXIS_TIMING_FIELDS[event.timing_intent]
                if field not in event.mode_numeric_fields
            )
            if missing:
                raise ValueError(
                    "Q axis event lacks planned launch or timing prerequisites: "
                    + ", ".join(missing)
                )
        for relation in self.support_relations:
            event = event_by_id.get(relation.event_id)
            if event is None or event.slot != "support":
                raise ValueError("Support relations must reference an event in the Support slot")
        for gap in self.runtime_gaps:
            event = event_by_id.get(gap.event_id)
            if event is None or event.runtime_gap_id != gap.gap_id:
                raise ValueError("Runtime GAPs must be attached to an unmapped event")
        for path in self.resource_paths:
            if (
                len(set(path.producer_event_ids)) != len(path.producer_event_ids)
                or len(set(path.consumer_event_ids)) != len(path.consumer_event_ids)
            ):
                raise ValueError("Resource path event IDs must be unique")
            referenced = [*path.producer_event_ids, *path.consumer_event_ids]
            if any(event_id not in event_by_id for event_id in referenced):
                raise ValueError("Resource paths must reference declared events")
            if any(
                event_by_id[event_id].kind != "resource_gain"
                or event_by_id[event_id].reference.id != path.resource_id
                for event_id in path.producer_event_ids
            ):
                raise ValueError("Resource producers must gain the declared Resource")
            if any(
                event_by_id[event_id].kind != "resource_spend"
                or event_by_id[event_id].reference.id != path.resource_id
                for event_id in path.consumer_event_ids
            ):
                raise ValueError("Resource consumers must spend the declared Resource")
        for state in self.states:
            relation_ids = [
                *state.creator_event_ids,
                *state.reader_event_ids,
                *state.consumer_event_ids,
                *state.reactive_event_ids,
            ]
            if len(set(relation_ids)) != len(relation_ids):
                raise ValueError("State relation event IDs must be unique")
            referenced = [
                *state.creator_event_ids, *state.reader_event_ids,
                *state.consumer_event_ids, *state.reactive_event_ids,
            ]
            if any(event_id not in event_by_id for event_id in referenced):
                raise ValueError("State paths must reference declared events")
            if any(
                event_by_id[event_id].kind != "state_apply"
                or event_by_id[event_id].reference.id != state.state_id
                for event_id in state.creator_event_ids
            ):
                raise ValueError("State creators must apply the declared State")
            if any(
                event_by_id[event_id].kind != "damage"
                or event_by_id[event_id].reference is None
                or event_by_id[event_id].reference.id != state.state_id
                for event_id in state.reader_event_ids
            ):
                raise ValueError("State readers must condition on the declared State")
            if any(
                event_by_id[event_id].kind not in {"state_consume", "state_clear"}
                or event_by_id[event_id].reference.id != state.state_id
                for event_id in state.consumer_event_ids
            ):
                raise ValueError("State consumers must consume or clear the declared State")
            if any(
                event_by_id[event_id].kind != "reactive_damage"
                or event_by_id[event_id].reference.id != state.state_id
                for event_id in state.reactive_event_ids
            ):
                raise ValueError("Reactive consumers must reference the declared State")
        if any(
            order.before_event_id not in event_by_id
            or order.after_event_id not in event_by_id
            or order.before_event_id == order.after_event_id
            for order in self.event_order
        ):
            raise ValueError("event order must reference two distinct declared events")
        return self


def _dependency_groups(plan) -> list[list[str]]:
    active = [
        slot for slot in ALL_SKILL_SLOTS if plan.blueprint["skills"][slot]["status"] == "DEFINED"
    ]
    neighbors = {slot: set() for slot in active}
    references = defaultdict(set)
    for edge in plan.findings["dependency_edges"]:
        reference = edge["reference"]
        if reference is not None:
            references[(reference["namespace"], reference["id"])].add(edge["slot"])
        for source in edge.get("source_skill_slots") or ():
            if source in neighbors:
                neighbors[edge["slot"]].add(source)
                neighbors[source].add(edge["slot"])
    for slots in references.values():
        for slot in slots:
            neighbors[slot].update(slots)

    groups = []
    visited = set()
    for slot in active:
        if slot in visited:
            continue
        component = set()
        pending = [slot]
        while pending:
            member = pending.pop()
            if member not in component:
                component.add(member)
                pending.extend(neighbors[member] - component)
        visited.update(component)
        groups.append([member for member in active if member in component])
    return groups


def _maps_planned_gap(skill: dict, planned: dict) -> bool:
    # Preserve exact proposal triggers. Detect an executable copy even when
    # a response leaves the original proposal untouched in the action list.
    gaps = {
        (action["kind"], action["target"], action["trigger_text"])
        for _, action in _actions(planned, "skill")
        if action.get("runtime_gap")
    }
    return any(
        action["timing_intent"] is not None
        and (action["kind"], action["target"], action["trigger_text"]) in gaps
        for _, action in _actions(skill, "skill")
    )


def _rewrite_schema_definition_refs(value: Any, prefix: str) -> Any:
    """Namespace local definition references while merging a focused schema."""
    if isinstance(value, list):
        return [_rewrite_schema_definition_refs(item, prefix) for item in value]
    if not isinstance(value, dict):
        return value
    rewritten = {}
    for key, item in value.items():
        if key == "$ref" and isinstance(item, str) and item.startswith("#/$defs/"):
            name = item.removeprefix("#/$defs/").replace("~1", "/").replace("~0", "~")
            rewritten[key] = f"#/$defs/{prefix}{name}"
        else:
            rewritten[key] = _rewrite_schema_definition_refs(item, prefix)
    return rewritten


def _group_skill_shape_schema() -> dict:
    """Keep the small Skill root shape; canonical Typed validators check actions locally."""
    source = SkillMechanicIntentIRV1.model_json_schema()
    properties = {}
    for name, field_schema in source["properties"].items():
        if name in {"actions", "modes", "reactive_damage"}:
            properties[name] = {
                "type": "array",
                "maxItems": field_schema.get("maxItems"),
                "items": {"type": "object"},
            }
        else:
            properties[name] = deepcopy(field_schema)
    return {
        "type": "object",
        "properties": properties,
        "required": source.get("required", []),
        "additionalProperties": False,
    }


def _group_response_schema(
    slots: list[str],
    *,
    include_mechanic_program: bool = False,
    include_global_fields: bool = False,
    mechanism_notes_remaining: int = 24,
) -> dict:
    """Build the current group's envelope without repeating the whole SkillKit schema."""
    if include_mechanic_program and not include_global_fields:
        raise ValueError("Mechanic Program output is only allowed on the final group.")
    schema = {
        "title": _B2_SCHEMA_VERSION,
        "type": "object",
        "$defs": {"GroupSkill": _group_skill_shape_schema()},
        "properties": {
            "skills": {
                "type": "object",
                "properties": {
                    slot: {"$ref": "#/$defs/GroupSkill"} for slot in slots
                },
                "required": slots,
                "additionalProperties": False,
            }
        },
        "required": ["skills"],
        "additionalProperties": False,
    }
    if include_global_fields:
        canonical = dict(
            response_contract_for(COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1).json_schema
        )
        for field in ("dynamic_resource_scaling_version", "mechanism_notes"):
            schema["properties"][field] = deepcopy(canonical["properties"][field])
            schema["required"].append(field)
        schema["properties"]["mechanism_notes"]["maxItems"] = mechanism_notes_remaining
        schema["properties"]["mechanism_notes"]["items"]["maxLength"] = 500
    if include_mechanic_program:
        program_schema = deepcopy(MechanicProgramProposalV1.model_json_schema())
        program_definitions = program_schema.pop("$defs", {})
        prefix = "MechanicProgram"
        schema["$defs"].update(
            {
                f"{prefix}{name}": _rewrite_schema_definition_refs(definition, prefix)
                for name, definition in program_definitions.items()
            }
        )
        schema["properties"]["mechanic_program"] = _rewrite_schema_definition_refs(
            program_schema, prefix
        )
        schema["required"].append("mechanic_program")

    skill_group = {
        "type": "object",
        "properties": schema["properties"],
        "required": schema["required"],
        "additionalProperties": False,
    }
    plan_revision = {
        "type": "object",
        "properties": {
            "plan_revision_required": _B2PlanRevision.model_json_schema(),
        },
        "required": ["plan_revision_required"],
        "additionalProperties": False,
    }
    return {
        "title": _B2_SCHEMA_VERSION,
        "type": "object",
        "$defs": schema["$defs"],
        "oneOf": [skill_group, plan_revision],
    }


def _group_root_keys(schema: dict) -> list[str]:
    """Return the required root keys for the normal skill-group branch."""
    return list(schema["oneOf"][0]["required"])


def _typed_action_contract(concept, slots: list[str]) -> dict:
    """Project canonical Typed fields and event rules onto this dependency group."""
    contract = stage_b_mechanic_intent_contract(concept)
    combinations = []
    kinds = set()
    for row in stage_b_intent_combinations(contract):
        relevant_slots = sorted(set(row["slots"]) & set(slots))
        if not relevant_slots:
            continue
        kinds.update(row["kind"])
        combinations.append({**row, "slots": relevant_slots})
    return {
        "schema_version": contract["version"],
        "skill_fields": sorted(SkillMechanicIntentIRV1.model_fields),
        "action_common_fields": contract["action_fields"]["common"],
        "action_fields_by_kind": {
            kind: contract["action_fields"]["by_kind"][kind]
            for kind in sorted(kinds)
        },
        "allowed_event_combinations": combinations,
        "event_rules": contract["action_event_rules"],
        "runtime_gap_rule": contract["runtime_gap_rule"],
        "q_axis_timing": contract["q_axis_timing"] if "q" in slots else None,
    }


def _group_plan_projection(plan, slots: list[str]) -> dict:
    """Return only the B1 plan rows needed by this B2 dependency component."""
    lightweight = _B1DependencyPlan.model_validate(
        plan.findings["lightweight_plan"]
    )
    events = [event for event in lightweight.events if event.slot in slots]
    event_ids = {event.event_id for event in events}
    resource_paths = [
        path.model_dump(mode="json")
        for path in lightweight.resource_paths
        if set(path.producer_event_ids + path.consumer_event_ids) & event_ids
    ]
    states = [
        state.model_dump(mode="json")
        for state in lightweight.states
        if set(
            state.creator_event_ids
            + state.reader_event_ids
            + state.consumer_event_ids
            + state.reactive_event_ids
        )
        & event_ids
    ]
    return {
        "plan_sha256": plan.findings.get("plan_sha256"),
        "skill_roles": {
            slot: lightweight.skill_roles[slot].model_dump(mode="json")
            for slot in slots
        },
        "events": [event.model_dump(mode="json") for event in events],
        "resource_paths": resource_paths,
        "states": states,
        "event_order": [
            order.model_dump(mode="json")
            for order in lightweight.event_order
            if order.before_event_id in event_ids and order.after_event_id in event_ids
        ],
        "support_relations": [
            relation.model_dump(mode="json")
            for relation in lightweight.support_relations
            if relation.event_id in event_ids
        ],
        "runtime_gaps": [
            gap.model_dump(mode="json")
            for gap in lightweight.runtime_gaps
            if gap.event_id in event_ids
        ],
        "decision_branches": [
            branch.model_dump(mode="json")
            for branch in lightweight.decision_branches
            if set(branch.skill_slots) & set(slots)
        ],
        "feature_constraints": [
            feature.model_dump(mode="json")
            for feature in lightweight.feature_constraints
            if set(feature.skill_slots) & set(slots)
        ],
    }


def _completed_skill_summaries(skills: dict[str, dict], slots: set[str]) -> dict[str, dict]:
    """Summarize only previously generated skills linked to this B2 group."""
    summaries = {}
    for slot in sorted(slots):
        skill = skills.get(slot)
        if not isinstance(skill, dict):
            continue
        actions = []
        for mode in [None, *skill.get("modes", [])]:
            mode_actions = skill.get("actions", []) if mode is None else mode["actions"]
            for action in mode_actions:
                reference = (
                    action.get("resource")
                    or action.get("state")
                    or action.get("condition_state")
                )
                actions.append(
                    {
                        "kind": action["kind"],
                        "reference": reference,
                        "target": action["target"],
                        "timing_intent": action["timing_intent"],
                        "trigger_text": action["trigger_text"],
                        "runtime_gap": action.get("runtime_gap"),
                        "mode_name": mode["name"] if mode else None,
                    }
                )
        summaries[slot] = {
            "status": skill["status"],
            "name": skill.get("name"),
            "role_in_loop": skill.get("role_in_loop"),
            "input_type": skill.get("input_type"),
            "activation_cost_mode": skill.get("activation_cost_mode"),
            "actions": actions,
        }
    return summaries


def _b1_schema(concept, event_rules: list[dict]) -> dict:
    """Project field shapes and single-event Runtime admission into the wire schema."""
    schema = _B1DependencyPlan.model_json_schema()
    events = schema["properties"]["events"]["items"]
    mode_shapes = [
        {"properties": {
            "mode_name": {"type": "null"},
            "mode_condition": {"type": "null"},
            "mode_numeric_fields": {"maxItems": 0},
        }},
        {
            "properties": {
                "mode_name": {"type": "string"},
                "mode_condition": {"type": "string"},
            },
            "required": ["mode_name", "mode_condition"],
        },
    ]
    gap_shapes = [
        {
            "properties": {
                "timing_intent": {"type": "null"},
                "runtime_gap_id": {"type": "string"},
            },
            "required": ["runtime_gap_id"],
        },
        {"properties": {
            "timing_intent": {"type": "string"},
            "runtime_gap_id": {"type": "null"},
        }},
    ]
    # These alternatives share the table consumed by _validate_dependency_plan.
    # Cross-event facts (e.g. who creates a State before a reaction) stay local.
    mapped_events = [
        {"properties": {"kind": {"const": "reactive_damage"}}},
        {"properties": {"timing_intent": {"type": "null"}}},
    ]
    for rule in event_rules:
        timing = rule["timing_intent"]
        requires_mode = rule["mode"] == "required"
        fields = {
            "kind": {"enum": rule["kind"]},
            "slot": {"enum": rule["slots"]},
            "timing_intent": {"const": timing},
        }
        if requires_mode:
            fields["mode_name"] = {"type": "string"}
        elif rule["mode"] == "main":
            fields["mode_name"] = {"type": "null"}
        branch = {"properties": fields}
        required = []
        if requires_mode:
            required.append("mode_name")
        if rule["state_operations"]:
            fields["state_operation"] = {"enum": rule["state_operations"]}
            required.append("state_operation")
        if timing in _Q_AXIS_TIMING_FIELDS:
            fields["mode_numeric_fields"] = {"allOf": [
                {"contains": {"const": field}} for field in _Q_AXIS_TIMING_FIELDS[timing]
            ]}
            required.append("mode_numeric_fields")
        if required:
            branch["required"] = required
        mapped_events.append(branch)
    events["allOf"] = [
        {"oneOf": mode_shapes},
        {"oneOf": gap_shapes},
        {"anyOf": mapped_events},
    ]
    for kind, slots_field in (
        ("resource_gain", "gained_by_slots"),
        ("resource_spend", "spent_by_slots"),
    ):
        routes = []
        for resource in concept.resources:
            slots = getattr(resource, slots_field)
            if slots:
                routes.append({"properties": {
                    "slot": {"enum": list(slots)},
                    "reference": {"properties": {"id": {"const": resource.resource_id}}},
                }})
        events["allOf"].append({
            "if": {"properties": {"kind": {"const": kind}}},
            "then": {"anyOf": routes} if routes else False,
        })

    schema["$defs"]["_B1StatePath"]["allOf"] = [{
        "if": {"properties": {"lifecycle": {"const": "event_bound"}}},
        "then": {
            "properties": {"expires_on_intent": {"type": "string"}},
            "required": ["expires_on_intent"],
        },
        "else": {"properties": {"expires_on_intent": {"type": "null"}}},
    }]
    role_rules = [{
        "if": {"properties": {"status": {"const": "DEFINED"}}},
        "then": {"properties": {"input_type": {"type": "string"}}},
    }]
    for cost, fields in _ACTIVATION_FIELDS_BY_COST.items():
        prerequisite = {"properties": {"activation_numeric_fields": {"const": fields}}}
        if fields:
            prerequisite["required"] = ["activation_numeric_fields"]
        role_rules.append({
            "if": {"properties": {"activation_cost_mode": {"const": cost}}},
            "then": prerequisite,
        })
    schema["$defs"]["_B1SkillRole"]["allOf"] = role_rules
    slot_rules = {
        slot: {"properties": {"status": {"const": "DEFINED"}}}
        for slot in REQUIRED_SKILL_SLOTS
    }
    slot_rules["support"]["properties"]["input_type"] = {"const": "support_switch"}
    for slot in ("e", "q"):
        slot_rules[slot]["properties"]["activation_cost_mode"] = {"type": "string"}
    schema["properties"]["skill_roles"]["properties"] = slot_rules
    if concept.player_decision:
        alternatives = [choice.action for choice in concept.player_decision.alternatives]
        branches = schema["properties"]["decision_branches"]
        branches["minItems"] = branches["maxItems"] = len(alternatives)
        schema["required"].append("decision_branches")
        branch = schema["$defs"]["_B1DecisionBranch"]
        branch["properties"]["choice_action"]["enum"] = alternatives
        if _uses_echo_reference_contract(concept):
            branch["properties"]["window_state_id"] = {"type": "string", "minLength": 2, "maxLength": 40}
            branch["required"].append("window_state_id")
            schema["required"].append("runtime_gaps")
            schema["properties"]["runtime_gaps"]["allOf"] = [
                {"contains": {"properties": {"gap_id": {"const": gap_id}}}, "maxContains": 1}
                for gap_id in (_ECHO_FOLDBACK_GAP, _ECHO_SPLIT_GAP)
            ]
    return schema


def _compact_json(value) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _rough_token_range(serialized: str) -> tuple[int, int]:
    """Estimate a broad content-token range without claiming Provider usage."""
    cjk_characters = sum(
        "\u3400" <= character <= "\u9fff" or "\uf900" <= character <= "\ufaff"
        for character in serialized
    )
    other_characters = len(serialized) - cjk_characters
    return (
        cjk_characters + (other_characters + 3) // 4,
        cjk_characters + (other_characters + 1) // 2,
    )


def _plan_event_rules(concept) -> list[dict]:
    compact = []
    for row in stage_b_intent_combinations(stage_b_mechanic_intent_contract(concept)):
        if row["timing_intent"] is None:
            continue
        compact.append(
            {
                "kind": row["kind"],
                "slots": row["slots"],
                "timing_intent": row["timing_intent"],
                "mode": row["mode"],
                "state_operations": row["state_operations"],
            }
        )
    return compact


def _uses_echo_reference_contract(concept) -> bool:
    """Apply the confirmed echo rules only to this exact frozen Stage A."""
    return _content_sha256(concept.model_dump(mode="json")) == _ECHO_REFERENCE_STAGE_A_SHA256


def _stage_a_plan_requirements(concept) -> dict:
    """Separate frozen Stage A bindings from choices left to B1/B2."""
    requirements = {
        "frozen_decision_choices": [
            choice.model_dump(mode="json") for choice in concept.player_decision.alternatives
        ] if concept.player_decision else [],
        "decision_path": (
            "每条路径引用已声明事件，依次相连直至收益。未实现步骤使用带 GAP 的事件。"
            "需要时窗时绑定非 persistent State，路径必须含创建及后续使用。"
        ),
        "open_design": "可以设计技能职责、State 的稳定 ID、合法协同与非冻结细节，时长数值留给 Stage C。",
    }
    if _uses_echo_reference_contract(concept):
        requirements["frozen_echo"] = {
            "resource": "echo_count 的生产和消费均归 E。穿过已有回响的消费缺少事件，登记 GAP。",
            "window": (
                "同一个 timed State 表示场上唯一短时回响。折返点打开窗口，自然超时或消费关闭。"
                "E 在折返点创建 State，不可用 activation 或普通命中冒充实际折返点。"
            ),
            "foldback_gap": {
                "gap_id": _ECHO_FOLDBACK_GAP, "slot": "e", "kind": "state_apply",
                "state_operation": "create", "timing_intent": None,
                "design_intent": "E 的折返弹道抵达折返点时，在该位置留下短时回响。",
            },
            "split_gap": {
                "gap_id": _ECHO_SPLIT_GAP, "kind": ["damage", "trigger"], "timing_intent": None,
                "design_intent": "穿过回响后，两枚弹道分别命中并按原设定留下回响。",
            },
            "branch_order": (
                "两条路径都要引用 E 创建、E 登记储备、E 消费、独立分裂收益，且先登记再消费。"
                "立即分支直接兑现，等待分支在消费前经过合法 Support 切入，"
                f"或声明聚敌条件缺口 {_ECHO_WAIT_GAP}。不增加第三个分支。"
            ),
        }
    return requirements


def _stage_a_intent_bindings(concept) -> dict[str, list[dict[str, Any]]]:
    """Assign prompt-local references to Stage A facts without changing their IDs."""
    resources = [
        {
            "resource_ref": f"resource_{index}",
            **resource.model_dump(mode="json"),
        }
        for index, resource in enumerate(concept.resources, start=1)
    ]
    features = [
        {"feature_ref": f"feature_{index}", "feature_id": feature_id}
        for index, feature_id in enumerate(concept.core_mechanic.mechanic_features, start=1)
    ]
    choices = [
        {
            "choice_ref": f"choice_{index}",
            "opportunity_cost_ref": f"opportunity_cost_{index}",
            **choice.model_dump(mode="json"),
        }
        for index, choice in enumerate(
            concept.player_decision.alternatives if concept.player_decision else (),
            start=1,
        )
    ]
    synergy = (
        concept.team_synergy.model_dump(mode="json")
        if concept.team_synergy is not None
        else None
    )
    team_synergies = (
        [{"team_synergy_ref": "team_synergy_1", **synergy}]
        if isinstance(synergy, dict)
        and any(synergy.get(key) for key in ("trigger", "effect", "limitation", "partner_ids"))
        else []
    )

    runtime_gaps: list[dict[str, Any]] = []

    def collect_gap_bindings(value: Any, path: str) -> None:
        if isinstance(value, dict):
            if isinstance(value.get("gap_id"), str) and isinstance(
                value.get("design_intent"), str
            ):
                runtime_gaps.append(
                    {
                        "gap_ref": f"gap_{len(runtime_gaps) + 1}",
                        "source_path": path,
                        **value,
                    }
                )
                return
            for key, item in value.items():
                collect_gap_bindings(item, f"{path}.{key}" if path else key)
        elif isinstance(value, list):
            for index, item in enumerate(value):
                collect_gap_bindings(item, f"{path}[{index}]")

    collect_gap_bindings(_stage_a_plan_requirements(concept), "stage_a_plan_requirements")
    return {
        "resources": resources,
        "features": features,
        "choices": choices,
        "team_synergies": team_synergies,
        "runtime_gaps": runtime_gaps,
    }


def _issue(path: str, code: str) -> dict:
    return {"field_path": path, "rule_code": code}


def _transitive_event_order(plan: _B1DependencyPlan) -> dict[str, set[str]]:
    successors = {event.event_id: set() for event in plan.events}
    for item in plan.event_order:
        successors[item.before_event_id].add(item.after_event_id)
    reachability = {event_id: set() for event_id in successors}
    for event_id in successors:
        pending = list(successors[event_id])
        while pending:
            target = pending.pop()
            if target in reachability[event_id]:
                continue
            reachability[event_id].add(target)
            pending.extend(successors[target] - reachability[event_id])
    return reachability


def _decision_path_issues(plan, events, states, reachability) -> list[dict]:
    issues = []
    for index, branch in enumerate(plan.decision_branches):
        path = branch.event_path
        field = f"decision_branches[{index}]"
        if (
            any(event_id not in events for event_id in path)
            or len(set(path)) != len(path)
            or not {events[event_id].slot for event_id in path}.issubset(branch.skill_slots)
            or any(after not in reachability[before] for before, after in zip(path, path[1:]))
        ):
            issues.append(_issue(f"{field}.event_path", "DECISION_EVENT_PATH_INCOMPLETE"))
            continue
        if branch.window_state_id is None:
            if any(
                event_id in state.reader_event_ids
                or event_id in state.consumer_event_ids
                or event_id in state.reactive_event_ids
                for state in states.values() if state.lifecycle != "persistent"
                for event_id in path
            ):
                issues.append(_issue(f"{field}.window_state_id", "DECISION_STATE_WINDOW_REQUIRED"))
            continue
        state = states.get(branch.window_state_id)
        if state is None or state.lifecycle == "persistent":
            issues.append(_issue(f"{field}.window_state_id", "DECISION_STATE_WINDOW_REQUIRED"))
            continue
        # The window must be shown on this branch, including a use strictly after creation.
        created = next((i for i, event_id in enumerate(path) if event_id in state.creator_event_ids), None)
        uses = {*state.reader_event_ids, *state.consumer_event_ids, *state.reactive_event_ids}
        if created is None or not uses.intersection(path[created + 1:]):
            issues.append(_issue(f"{field}.event_path", "DECISION_STATE_WINDOW_PATH_INCOMPLETE"))
    paths = [tuple(branch.event_path) for branch in plan.decision_branches]
    if len(set(paths)) != len(paths):
        issues.append(_issue("decision_branches", "DECISION_EVENT_PATHS_IDENTICAL"))
    return issues


def _echo_reference_plan_issues(plan, concept, events, states) -> list[dict]:
    """Check the confirmed short window and unsupported effects by typed IDs."""
    by_gap = {event.runtime_gap_id: event for event in plan.events if event.runtime_gap_id}
    foldback = by_gap.get(_ECHO_FOLDBACK_GAP)
    if (
        not isinstance(foldback, _B1StateApplyEvent)
        or foldback.slot != "e"
        or foldback.state_operation != "create"
    ):
        return [_issue("runtime_gaps", "ECHO_FOLDBACK_GAP_REQUIRED")]
    window = states.get(foldback.reference.id)
    if window is None or window.lifecycle != "timed" or window.creator_event_ids != [foldback.event_id]:
        return [_issue("states", "ECHO_TIMED_FOLDBACK_WINDOW_REQUIRED")]
    split = by_gap.get(_ECHO_SPLIT_GAP)
    if split is None or split.kind not in {"damage", "trigger"}:
        return [_issue("runtime_gaps", "ECHO_INDEPENDENT_SPLIT_GAP_REQUIRED")]

    echo_events = [
        event for event in plan.events
        if isinstance(event, _B1ResourceEvent)
        and event.slot == "e" and event.reference.id == "echo_count"
    ]
    gain_ids = {event.event_id for event in echo_events if event.kind == "resource_gain"}
    spend_ids = {
        event.event_id for event in echo_events
        if event.kind == "resource_spend" and event.runtime_gap_id
    }
    state_consumers = set(window.consumer_event_ids)
    immediate, delayed = (choice.action for choice in concept.player_decision.alternatives)
    issues = []
    for index, branch in enumerate(plan.decision_branches):
        field = f"decision_branches[{index}]"
        path = branch.event_path
        if branch.window_state_id != window.state_id:
            issues.append(_issue(f"{field}.window_state_id", "ECHO_TIMED_FOLDBACK_WINDOW_REQUIRED"))
        if (
            foldback.event_id not in path
            or path[-1] != split.event_id
            or not spend_ids.intersection(path)
            or not state_consumers.intersection(path)
        ):
            issues.append(_issue(f"{field}.event_path", "ECHO_FOLDBACK_SPEND_SPLIT_PATH_REQUIRED"))
            continue
        creation = path.index(foldback.event_id)
        settlement = next(
            i for i, event_id in enumerate(path) if event_id in spend_ids | state_consumers
        )
        if creation >= settlement:
            issues.append(_issue(f"{field}.event_path", "ECHO_FOLDBACK_SPEND_SPLIT_PATH_REQUIRED"))
            continue
        if not gain_ids.intersection(path[:settlement]):
            issues.append(_issue(f"{field}.event_path", "ECHO_GAIN_BEFORE_SPEND_REQUIRED"))
        wait_gate = any(
            (events[event_id].slot == "support" and events[event_id].timing_intent == "support_entry")
            or (
                events[event_id].kind == "trigger"
                and events[event_id].runtime_gap_id == _ECHO_WAIT_GAP
            )
            for event_id in path[creation + 1:settlement] if event_id in events
        )
        if (branch.choice_action == delayed and not wait_gate) or (
            branch.choice_action == immediate and wait_gate
        ):
            issues.append(_issue(f"{field}.event_path", "ECHO_TIMING_CHOICE_NOT_DISTINCT"))
    return issues


def _validate_dependency_plan(plan: _B1DependencyPlan, concept) -> list[dict]:
    """Validate Stage A bindings, event-table admission and dependency order."""
    issues = []
    events = {event.event_id: event for event in plan.events}
    resources = {resource.resource_id: resource for resource in concept.resources}
    planned_resources = {path.resource_id: path for path in plan.resource_paths}
    planned_states = {state.state_id: state for state in plan.states}

    if len(planned_resources) != len(plan.resource_paths):
        issues.append(_issue("resource_paths", "RESOURCE_ID_DUPLICATE"))
    if set(planned_resources) != set(resources):
        issues.append(_issue("resource_paths", "STAGE_A_RESOURCE_SET_MISMATCH"))
    for resource_id, source in resources.items():
        path = planned_resources.get(resource_id)
        if path is None:
            continue
        producers = [events[event_id] for event_id in path.producer_event_ids]
        consumers = [events[event_id] for event_id in path.consumer_event_ids]
        allowed_gains = set(source.gained_by_slots)
        allowed_spends = set(source.spent_by_slots)
        if bool(allowed_gains) != bool(producers):
            issues.append(_issue(f"resources.{resource_id}.producers", "RESOURCE_GAIN_PATH_MISSING"))
        if bool(allowed_spends) != bool(consumers):
            issues.append(_issue(f"resources.{resource_id}.consumers", "RESOURCE_SPEND_PATH_MISSING"))
        if any(event.reference.id != resource_id for event in [*producers, *consumers]):
            issues.append(_issue(f"resources.{resource_id}", "RESOURCE_EVENT_REFERENCE_MISMATCH"))

    if len(planned_states) != len(plan.states):
        issues.append(_issue("states", "STATE_ID_DUPLICATE"))
    event_contract = _plan_event_rules(concept)
    for event in plan.events:
        if isinstance(event, _B1ResourceEvent) and event.reference.id in resources:
            resource = resources[event.reference.id]
            path = planned_resources.get(resource.resource_id)
            is_gain = event.kind == "resource_gain"
            allowed_slots = resource.gained_by_slots if is_gain else resource.spent_by_slots
            if event.slot not in allowed_slots:
                rule = "RESOURCE_GAIN_SLOT_UNSUPPORTED" if is_gain else "RESOURCE_SPEND_SLOT_UNSUPPORTED"
                issues.append(_issue(f"events.{event.event_id}.slot", rule))
            routed_ids = (
                path.producer_event_ids if is_gain else path.consumer_event_ids
            ) if path else ()
            if event.event_id not in routed_ids:
                issues.append(_issue(f"events.{event.event_id}", "RESOURCE_EVENT_PATH_NOT_DECLARED"))
        if event.reference is not None:
            namespace = event.reference.namespace
            known = planned_resources if namespace == "resource" else planned_states
            if event.reference.id not in known:
                issues.append(_issue(f"events.{event.event_id}.reference", "DEPENDENCY_NOT_DECLARED"))
            elif namespace == "state":
                state = planned_states[event.reference.id]
                relation = {
                    "state_apply": state.creator_event_ids,
                    "state_consume": state.consumer_event_ids,
                    "state_clear": state.consumer_event_ids,
                    "damage": state.reader_event_ids,
                    "reactive_damage": state.reactive_event_ids,
                }[event.kind]
                if event.event_id not in relation:
                    issues.append(_issue(f"events.{event.event_id}.reference", "STATE_EVENT_PATH_NOT_DECLARED"))
        if event.kind == "reactive_damage":
            if event.timing_intent != "direct_hit" or event.runtime_gap_id is not None:
                issues.append(_issue(f"events.{event.event_id}", "REACTIVE_EVENT_CONTRACT_INVALID"))
            if any(
                slot not in plan.skill_roles or plan.skill_roles[slot].status != "DEFINED"
                for slot in event.source_skill_slots
            ):
                issues.append(_issue(f"events.{event.event_id}.source_skill_slots", "PLAN_SOURCE_SLOT_UNDEFINED"))
            continue
        if event.timing_intent is None:
            continue
        matches = [
            row
            for row in event_contract
            if event.kind in row["kind"]
            and event.slot in row["slots"]
            and event.timing_intent == row["timing_intent"]
            and (
                event.state_operation is None
                or not row["state_operations"]
                or event.state_operation in row["state_operations"]
            )
            and (row["mode"] != "required" or event.mode_name is not None)
            and (row["mode"] != "main" or event.mode_name is None)
        ]
        if not matches:
            issues.append(_issue(f"events.{event.event_id}.timing_intent", "ACTION_EVENT_UNSUPPORTED"))

    if not any(
        event.slot == "support"
        and event.timing_intent == "support_entry"
        and event.runtime_gap_id is None
        for event in plan.events
    ):
        issues.append(_issue("skills.support.actions", "SUPPORT_LEGAL_SWITCH_EVENT_REQUIRED"))

    if any(
        state.lifecycle == "event_bound" and state.expires_on_intent is None
        for state in plan.states
    ):
        issues.append(_issue("states.expires_on_intent", "STATE_EXPIRY_EVENT_REQUIRED"))

    reachability = _transitive_event_order(plan)
    if any(event_id in reachability[event_id] for event_id in events):
        issues.append(_issue("event_order", "EVENT_ORDER_CYCLE"))
    for state in plan.states:
        for creator in state.creator_event_ids:
            for consumer in [
                *state.reader_event_ids,
                *state.consumer_event_ids,
                *state.reactive_event_ids,
            ]:
                if creator == consumer or consumer not in reachability[creator]:
                    issues.append(
                        _issue(
                            f"states.{state.state_id}.event_order",
                            "STATE_CREATION_ORDER_INVALID",
                        )
                    )
                    break
    for relation in plan.support_relations:
        if relation.related_skill_slot is not None:
            role = plan.skill_roles.get(relation.related_skill_slot)
            if role is None or role.status != "DEFINED":
                issues.append(
                    _issue(
                        f"support_relations.{relation.event_id}.related_skill_slot",
                        "PLAN_SOURCE_SLOT_UNDEFINED",
                    )
                )

    decisions = concept.player_decision.alternatives if concept.player_decision else []
    planned_choices = [branch.choice_action for branch in plan.decision_branches]
    if len(set(planned_choices)) != len(planned_choices) or set(planned_choices) != {
        choice.action for choice in decisions
    }:
        issues.append(_issue("decision_branches", "STAGE_A_DECISION_SET_MISMATCH"))
    for branch in plan.decision_branches:
        if any(
            plan.skill_roles[slot].status != "DEFINED" for slot in branch.skill_slots
        ):
            issues.append(_issue("decision_branches.skill_slots", "PLAN_SOURCE_SLOT_UNDEFINED"))
    issues.extend(_decision_path_issues(plan, events, planned_states, reachability))
    if _uses_echo_reference_contract(concept):
        issues.extend(_echo_reference_plan_issues(plan, concept, events, planned_states))
    planned_features = {item.feature_id for item in plan.feature_constraints}
    if planned_features != set(concept.core_mechanic.mechanic_features):
        issues.append(_issue("feature_constraints", "STAGE_A_FEATURE_SET_MISMATCH"))
    if len(planned_features) != len(plan.feature_constraints):
        issues.append(_issue("feature_constraints", "STAGE_A_FEATURE_DUPLICATE"))
    for feature in plan.feature_constraints:
        if any(
            plan.skill_roles[slot].status != "DEFINED" for slot in feature.skill_slots
        ):
            issues.append(_issue("feature_constraints.skill_slots", "PLAN_SOURCE_SLOT_UNDEFINED"))
    return issues


def _planning_blueprint(plan: _B1DependencyPlan) -> dict:
    """Project dependency rows into minimal intents for the existing B1 analyzer."""
    gaps = {gap.gap_id: gap for gap in plan.runtime_gaps}
    skills = {}
    for slot, role in plan.skill_roles.items():
        skills[slot] = {
            "status": role.status,
            "input_type": role.input_type,
            "trigger": role.duty,
            "role_in_loop": role.role_in_loop,
            "activation_cost_mode": role.activation_cost_mode,
            "actions": [],
            "modes": [
                {
                    "name": mode.name,
                    "condition": mode.condition,
                    "numeric_fields": list(mode.required_numeric_fields),
                    "actions": [],
                }
                for mode in role.mode_constraints
            ],
            "reactive_damage": [],
            "numeric_fields": list(role.activation_numeric_fields),
        }

    for event in plan.events:
        skill = skills[event.slot]
        if event.kind == "reactive_damage":
            skill["reactive_damage"].append(
                {
                    "state": event.reference.model_dump(mode="json"),
                    "source_skill_slots": event.source_skill_slots,
                    "source_mode_id": event.source_mode_id,
                    "target": event.target,
                    "unit": "percent_atk",
                    "growth_scaled": True,
                    "consume_state": event.consume_state,
                    "maximum_triggers": 1,
                    "trigger_text": event.trigger_text,
                }
            )
            continue
        action = {
            "kind": event.kind,
            "target": event.target,
            "trigger_text": event.trigger_text,
            "timing_intent": event.timing_intent,
        }
        if event.reference is not None:
            field = "resource" if event.reference.namespace == "resource" else "state"
            if event.kind == "damage" and field == "state":
                field = "condition_state"
            action[field] = event.reference.model_dump(mode="json")
        if event.kind == "damage":
            action["unit"] = "percent_atk"
        elif event.kind in {"heal", "shield"}:
            action["unit"] = "flat"
        if event.state_operation is not None:
            action["state_operation"] = event.state_operation
        if event.kind == "resource_spend":
            action["spend_policy"] = "FIXED"
        if event.runtime_gap_id is not None:
            gap = gaps[event.runtime_gap_id]
            action["runtime_gap"] = gap.missing_capability

        if event.mode_name is None:
            skill["actions"].append(action)
        else:
            mode = next(
                (item for item in skill["modes"] if item["name"] == event.mode_name),
                None,
            )
            if mode is None:
                mode = {
                    "name": event.mode_name,
                    "condition": event.mode_condition,
                    "numeric_fields": event.mode_numeric_fields,
                    "actions": [],
                }
                skill["modes"].append(mode)
            mode["actions"].append(action)

    for slot, skill in skills.items():
        for mode in skill["modes"]:
            if not mode["actions"]:
                mode["actions"].append(
                    {
                        "kind": "damage",
                        "target": "enemy",
                        "trigger_text": "B1 planning placeholder",
                        "timing_intent": "direct_hit",
                        "unit": "percent_atk",
                    }
                )
        if skill["status"] == "DEFINED" and not (
            skill["actions"] or skill["modes"] or skill["reactive_damage"]
        ):
            skill["actions"].append(
                {
                    "kind": "damage",
                    "target": "enemy",
                    "trigger_text": "B1 planning placeholder",
                    "timing_intent": "direct_hit",
                    "unit": "percent_atk",
                }
            )

    states = []
    for state in plan.states:
        states.append(
            {
                "state": {"namespace": "state", "id": state.state_id},
                "name": state.name,
                "purpose": state.purpose,
                "lifecycle": state.lifecycle,
                "expires_on_intent": state.expires_on_intent,
            }
        )
    return {
        "schema_version": COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
        "skills": skills,
        "states": states,
        "mechanism_notes": list(dict.fromkeys(
            gap.design_intent.strip()
            for gap in plan.runtime_gaps
            if gap.design_intent.strip()
        )),
        "mechanic_program": None,
    }


def _lightweight_stage_b_plan(concept, raw_plan: dict):
    """Validate the small B1 contract, then reuse the existing planner/compiler checks."""
    lightweight = _B1DependencyPlan.model_validate(raw_plan)
    issues = _validate_dependency_plan(lightweight, concept)
    if issues:
        return None, lightweight, issues
    typed = plan_stage_b(concept, project_blueprint(_planning_blueprint(lightweight)))
    issues = list(typed.findings["issues"])
    if issues:
        return None, lightweight, issues

    typed.findings["lightweight_plan"] = lightweight.model_dump(mode="json")
    typed.findings["event_order"] = [item.model_dump(mode="json") for item in lightweight.event_order]
    typed.findings["support_relations"] = [item.model_dump(mode="json") for item in lightweight.support_relations]
    typed.findings["decision_branches"] = [item.model_dump(mode="json") for item in lightweight.decision_branches]
    typed.findings["feature_constraints"] = [item.model_dump(mode="json") for item in lightweight.feature_constraints]
    for branch in lightweight.decision_branches:
        if len(branch.skill_slots) > 1:
            for slot in branch.skill_slots:
                typed.findings["dependency_edges"].append(
                    {
                        "field_path": f"decision_branches.{branch.choice_action}",
                        "slot": slot,
                        "kind": "player_decision",
                        "reference": None,
                        "source_skill_slots": [item for item in branch.skill_slots if item != slot],
                    }
                )
    for relation in lightweight.support_relations:
        if relation.related_skill_slot is not None:
            typed.findings["dependency_edges"].append(
                {
                    "field_path": f"support_relations.{relation.event_id}",
                    "slot": "support",
                    "kind": "support_relation",
                    "reference": None,
                    "source_skill_slots": [relation.related_skill_slot],
                }
            )
    for feature in lightweight.feature_constraints:
        if len(feature.skill_slots) > 1:
            for slot in feature.skill_slots:
                typed.findings["dependency_edges"].append(
                    {
                        "field_path": f"feature_constraints.{feature.feature_id}",
                        "slot": slot,
                        "kind": "feature_constraint",
                        "reference": None,
                        "source_skill_slots": [
                            item for item in feature.skill_slots if item != slot
                        ],
                    }
                )
    for order in lightweight.event_order:
        before = next(event for event in lightweight.events if event.event_id == order.before_event_id)
        after = next(event for event in lightweight.events if event.event_id == order.after_event_id)
        if before.slot != after.slot:
            typed.findings["dependency_edges"].append(
                {
                    "field_path": f"event_order.{before.event_id}.{after.event_id}",
                    "slot": before.slot,
                    "kind": "event_order",
                    "reference": None,
                    "source_skill_slots": [after.slot],
                }
            )

    # Projection-only actions satisfy the existing analyzer's required-action
    # invariant. Remove them without erasing the now-frozen B1 input/cost fields.
    for skill in typed.blueprint["skills"].values():
        skill["actions"] = [
            action
            for action in skill["actions"]
            if action.get("trigger_text") != "B1 planning placeholder"
        ]
        for mode in skill["modes"]:
            mode["actions"] = [
                action
                for action in mode["actions"]
                if action.get("trigger_text") != "B1 planning placeholder"
            ]
    return typed, lightweight, []


def _binding_snapshot(event: _B1Event, gaps: dict[str, _B1RuntimeGap]) -> dict:
    gap = gaps.get(event.runtime_gap_id) if event.runtime_gap_id else None
    reactive = isinstance(event, _B1ReactiveDamageEvent)
    return {
        "kind": event.kind,
        "reference": event.reference.model_dump(mode="json") if event.reference else None,
        "target": event.target,
        "state_operation": event.state_operation,
        "timing_intent": event.timing_intent,
        "trigger_text": event.trigger_text,
        "runtime_gap": gap.missing_capability if gap else None,
        "mode_name": event.mode_name,
        "mode_condition": event.mode_condition,
        "source_skill_slots": event.source_skill_slots if reactive else [],
        "source_mode_id": event.source_mode_id if reactive else None,
        "consume_state": event.consume_state if reactive else True,
    }


def _actual_binding_snapshot(skill: dict, planned_events: list[dict]) -> dict:
    records = []
    for mode in [None, *skill.get("modes", [])]:
        actions = skill.get("actions", []) if mode is None else mode["actions"]
        for action in actions:
            reference = (
                action.get("resource")
                or action.get("state")
                or action.get("condition_state")
            )
            record = {
                "kind": action["kind"],
                "reference": reference,
                "target": action["target"],
                "state_operation": action.get("state_operation"),
                "timing_intent": action["timing_intent"],
                "trigger_text": action["trigger_text"],
                "runtime_gap": action.get("runtime_gap"),
                "mode_name": mode["name"] if mode else None,
                "mode_condition": mode["condition"] if mode else None,
                "source_skill_slots": [],
                "source_mode_id": None,
                "consume_state": True,
            }
            # A local hit can be a locked decision milestone. Other local actions
            # remain B2 details as long as they don't introduce shared bindings.
            if (
                reference
                or action.get("runtime_gap")
                or action.get("kind") == "team_followup"
                or (skill.get("input_type") == "support_switch" and action.get("timing_intent") == "support_entry")
                or (
                    mode is not None
                    and action.get("timing_intent") in {"first_axis_beat", "second_axis_beat"}
                )
                or record in planned_events
            ):
                records.append(record)
    for action in skill.get("reactive_damage", []):
        records.append(
            {
                "kind": "reactive_damage",
                "reference": action["state"],
                "target": action["target"],
                "state_operation": None,
                "timing_intent": "direct_hit",
                "trigger_text": action["trigger_text"],
                "runtime_gap": None,
                "mode_name": None,
                "mode_condition": None,
                "source_skill_slots": action["source_skill_slots"],
                "source_mode_id": action.get("source_mode_id"),
                "consume_state": action.get("consume_state", True),
            }
        )
    return {
        "input_type": skill.get("input_type"),
        "activation_cost_mode": skill.get("activation_cost_mode"),
        "numeric_fields": sorted(skill.get("numeric_fields", [])),
        "modes": [
            {
                "name": mode["name"],
                "condition": mode["condition"],
                "numeric_fields": sorted(mode.get("numeric_fields", [])),
            }
            for mode in skill.get("modes", [])
        ],
        "events": sorted(records, key=lambda item: _compact_json(item)),
    }


def _expected_binding_snapshot(plan, slots: list[str]) -> dict[str, dict]:
    lightweight = _B1DependencyPlan.model_validate(plan.findings["lightweight_plan"])
    gaps = {gap.gap_id: gap for gap in lightweight.runtime_gaps}
    return {
        slot: {
            "status": lightweight.skill_roles[slot].status,
            "role_in_loop": lightweight.skill_roles[slot].role_in_loop,
            "input_type": lightweight.skill_roles[slot].input_type,
            "activation_cost_mode": lightweight.skill_roles[slot].activation_cost_mode,
            "activation_numeric_fields": sorted(
                lightweight.skill_roles[slot].activation_numeric_fields
            ),
            "mode_constraints": [
                {
                    "name": mode.name,
                    "condition": mode.condition,
                    "required_numeric_fields": sorted(mode.required_numeric_fields),
                }
                for mode in lightweight.skill_roles[slot].mode_constraints
            ],
            "events": sorted(
                (
                    _binding_snapshot(event, gaps)
                    for event in lightweight.events
                    if event.slot == slot
                ),
                key=_compact_json,
            ),
        }
        for slot in slots
    }


def _prompt_characters(prompt, model, *, legacy_full_schema: bool = False) -> int:
    return _prompt_measurements(
        prompt, model, legacy_full_schema=legacy_full_schema
    )["total_characters"]


def _prompt_measurements(prompt, model, *, legacy_full_schema: bool = False) -> dict[str, int]:
    if legacy_full_schema:
        messages = LiveLLMAdapter._provider_messages(prompt)
        negotiated = negotiate_response_contract(
            response_contract_for(prompt.response_format), model.profile.capabilities
        )
        messages = LiveLLMAdapter._include_negotiated_schema_guidance(
            prompt, messages, negotiated
        )
    else:
        messages = model._provider_messages(prompt)
        negotiated = model._response_contract(prompt)
        messages = model._include_negotiated_schema_guidance(prompt, messages, negotiated)
    return {
        "system_characters": sum(
            len(str(message["content"]))
            for message in messages
            if message.get("role") == "system"
        ),
        "user_characters": sum(
            len(str(message["content"]))
            for message in messages
            if message.get("role") == "user"
        ),
        "total_characters": sum(len(str(message["content"])) for message in messages),
    }


class _GroupedAdapter(LiveLLMAdapter):
    """Keep strict Stage B parsing and negotiate the isolated B1/B2 schemas."""

    @classmethod
    def _provider_messages(cls, prompt):
        phase = (prompt.authoring_payload or {}).get("phase")
        if phase in {"B1", "B2"}:
            # The base adapter adds a protocol suffix based on the registered
            # full Stage B parser name. Replace it completely so the actual wire
            # contract cannot contradict the phase-specific output schema.
            transport_prompt = replace(
                prompt,
                response_format=COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
            )
            messages = super()._provider_messages(transport_prompt)
            messages[0] = {
                "role": "system",
                "content": (
                    f"{prompt.system_contract}\n\n"
                    "Return only the phase-specific JSON object defined in the user payload."
                ),
            }
            return messages
        return super()._provider_messages(prompt)

    def _response_contract(self, prompt):
        payload = prompt.authoring_payload or {}
        if payload.get("phase") in {"B1", "B2"}:
            if payload["phase"] == "B1":
                requested = response_contract_for(COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1)
                schema = payload["b1_schema"]
                contract_name = _B1_SCHEMA_VERSION
            else:
                requested = response_contract_for(prompt.response_format)
                schema = payload["group_schema"]
                contract_name = _B2_SCHEMA_VERSION
            return negotiate_response_contract(
                replace(requested, name=contract_name, json_schema=schema),
                self.profile.capabilities,
            )
        return super()._response_contract(prompt)

    @classmethod
    def _include_negotiated_schema_guidance(cls, prompt, messages, negotiated):
        if (prompt.authoring_payload or {}).get("phase") in {"B1", "B2"}:
            # JSON Object receives the corresponding small schema in its payload.
            return messages
        return super()._include_negotiated_schema_guidance(prompt, messages, negotiated)


class _DecompositionService(CombatSkillKitDesignerApplication):
    def __init__(
        self,
        database,
        provider_client,
        world_adapter,
        numeric,
        scenario,
        artifact_store,
        *,
        stage_a_snapshot=None,
        allow_live_provider_experiments=False,
        live_provider_resolver=None,
    ):
        fake_route = SimpleNamespace(
            provider_id="deepseek", model_id="deepseek-flash", base_url=None
        )
        fake_adapter = _GroupedAdapter(
            provider_client,
            provider=fake_route.provider_id,
            model=fake_route.model_id,
            max_retries=0,
        )
        self._stage_a_snapshot = stage_a_snapshot
        self._allow_live_provider_experiments = allow_live_provider_experiments is True
        self._live_b1_provider_resolver = live_provider_resolver
        self._live_b1_lock = Lock()
        self._live_b1_started = False

        def build_model(configuration):
            route = getattr(configuration, "route", None)
            if (
                route is not None
                and route.provider_id == DEEPSEEK_OFFICIAL_PROVIDER_ID
                and route.model_id in _B1_MODELS
            ):
                return _make_live_b1_adapter(configuration)
            return fake_adapter

        super().__init__(
            database,
            world_adapter=world_adapter,
            live_provider_resolver=lambda: SimpleNamespace(route=fake_route),
            model_factory=build_model,
            response_artifact_store=artifact_store,
        )
        self._numeric_fixture = numeric
        self._scenario_fixture = deepcopy(scenario)

    def start_b1_experiment(self, payload: _B1ExperimentRequest) -> dict[str, Any]:
        """Create an independent scratch Run and dispatch only its B1 request."""
        if not self._allow_live_provider_experiments:
            raise WebApplicationError(
                "B1_LIVE_EXPERIMENT_DISABLED",
                "当前隔离应用没有显式启用真实 Provider 实验。",
                status_code=403,
                stage="skill_mechanics",
                retryable=False,
            )
        if (
            self._stage_a_snapshot is None
            or self.response_artifact_store is None
            or self._live_b1_provider_resolver is None
        ):
            raise WebApplicationError(
                "B1_LIVE_EXPERIMENT_NOT_CONFIGURED",
                "真实 B1 实验缺少只读 Stage A 快照、安全 Artifact 存储或 Provider 配置。",
                status_code=503,
                stage="skill_mechanics",
                retryable=False,
            )

        # Reserve the only live experiment before resolving credentials or
        # submitting work. A failed or malformed response cannot reopen it.
        with self._live_b1_lock:
            if self._live_b1_started:
                raise WebApplicationError(
                    "B1_LIVE_EXPERIMENT_ALREADY_STARTED",
                    "此隔离应用已使用唯一一次 B1 实验机会。",
                    status_code=409,
                    stage="skill_mechanics",
                    retryable=False,
                )
            self._live_b1_started = True

        try:
            source = read_stage_a_reference(
                Path(self._stage_a_snapshot), payload.reuse_core_from_run_id
            )
        except (OSError, sqlite3.Error, TypeError, ValueError, ValidationError):
            raise WebApplicationError(
                "B1_STAGE_A_REFERENCE_INVALID",
                "指定 Stage A Run 无法从只读 Studio 备份中验证。",
                status_code=409,
                stage="skill_mechanics",
                retryable=False,
            ) from None

        try:
            provider_configuration = self._live_b1_provider_resolver(
                payload.stage_b_model_experiment
            )
        except LLMProviderSettingsError as error:
            raise WebApplicationError(
                error.code,
                error.message,
                status_code=error.status_code,
                stage="ai_configuration",
                retryable=False,
            ) from None
        _validate_b1_live_provider_configuration(
            provider_configuration, payload.stage_b_model_experiment
        )

        if not self._generation_scheduler.try_reserve():
            raise WebApplicationError(
                "COMBAT_SKILLKIT_GENERATION_CAPACITY_REACHED",
                "隔离生成应用已有任务正在运行。",
                status_code=429,
                stage="generation_queue",
                retryable=False,
            )

        run_id = uuid4().hex
        route = provider_configuration.route
        scope = [
            "all",
            _PRODUCT_WORKBENCH_SCOPE,
            _V6_STAGE_B_ONLY_SCOPE,
            _B1_ONLY_SCOPE,
            _LIVE_B1_SCOPE,
        ]
        if payload.b1_output_mode == "mechanism_intent":
            scope.append(_MECHANISM_INTENT_B1_SCOPE)
        provenance = {
            "stage": "core_concept",
            "attempt_kind": "REUSED_CORE_CONCEPT",
            "attempt_state": "COMPLETED",
            "outcome": "SUCCEEDED",
            "response_contract": COMBAT_SKILLKIT_CONCEPT_IR_V2,
            "provider_call_status": "NOT_CALLED",
            "source_run_id": source["run_id"],
            "source_run_revision": source["revision"],
            "source_digest": source["stage_a_sha256"],
            "source_provider": source["provider"],
            "source_model": source["model"],
            "source_character_fingerprint": source["source_fingerprint"],
            "source_context_digest": source["context_sha256"],
            "source_snapshot_name": source["backup_name"],
            "target_provider": route.provider_id,
            "target_model": route.model_id,
            "target_operation": route.operation,
            "stage_b_model_experiment": payload.stage_b_model_experiment,
            "b1_output_mode": payload.b1_output_mode,
            "b1_response_contract": (
                COMBAT_SKILLKIT_MECHANISM_INTENT_V2
                if payload.b1_output_mode == "mechanism_intent"
                else _B1_SCHEMA_VERSION
            ),
            "stop_after_stage": "B1",
            "automatic_repair": "DISABLED",
            "b2_dispatch": "DISABLED",
        }
        try:
            with PersistenceUnitOfWork(
                self.database_path, transaction_mode="IMMEDIATE"
            ) as unit:
                repository = unit.combat_skillkit_generation_runs
                record = repository.create(
                    run_id,
                    character_id=source["character_id"],
                    source_fingerprint=source["source_fingerprint"],
                    brief=source["brief"],
                    character_context=source["character_context"],
                    provider=route.provider_id,
                    model=route.model_id,
                    scope=scope,
                    base_kit=source["base_kit"],
                    pipeline_version=6,
                )
                stage_status = dict(record.stage_status)
                stage_status.update(
                    core_concept="SUCCEEDED",
                    skill_mechanics="QUEUED",
                )
                record = repository.update(
                    run_id,
                    expected_revision=record.revision,
                    status="QUEUED",
                    current_stage=_MECHANIC_STAGE,
                    stage_status=stage_status,
                    core_proposal=source["concept"].model_dump(mode="json"),
                    audits=[provenance],
                )
        except Exception:
            self._generation_scheduler.release_reservation()
            raise

        try:
            self._submit_generation_worker(
                run_id, provider_configuration, start_stage=_MECHANIC_STAGE
            )
        except RuntimeError:
            self._generation_scheduler.release_reservation()
            self._mark_run_failed_before_provider(
                run_id,
                stage=_MECHANIC_STAGE,
                code="COMBAT_SKILLKIT_WORKER_UNAVAILABLE",
                reason_code="GENERATION_WORKER_UNAVAILABLE",
            )
        return self._generation_run_payload(self._load_generation_run(run_id))

    def _record(self, run_id, phase, status, **details):
        event = {**details, "stage": _AUDIT_STAGE, "phase": phase, "status": status}
        with PersistenceUnitOfWork(self.database_path, transaction_mode="IMMEDIATE") as unit:
            run = _get_generation_run(unit, run_id)
            unit.combat_skillkit_generation_runs.update(
                run_id, expected_revision=run.revision, audits=[*run.audits, event]
            )

    def _submit_generation_worker(self, run_id, provider, *, start_stage):
        self._record(run_id, "B1", "QUEUED")
        return super()._submit_generation_worker(run_id, provider, start_stage=start_stage)

    def _public_run(self, run_id):
        run = self._load_generation_run(run_id)
        events = [item for item in run.audits if item.get("stage") == _AUDIT_STAGE]
        if not events:
            raise WebApplicationError(
                "DECOMPOSITION_RUN_NOT_FOUND",
                "No isolated decomposition Run.",
                status_code=404,
                stage=_MECHANIC_STAGE,
                retryable=False,
            )
        result = self._generation_run_payload(run)
        response_event = next(
            (
                item
                for item in reversed(events)
                if item.get("phase") == "B1"
                and item.get("status") == "RESPONSE_RECEIVED"
            ),
            None,
        )
        response_artifact = (
            response_event.get("response_artifact")
            if isinstance(response_event, dict)
            else None
        )
        artifact_id = (
            response_artifact.get("diagnostic_artifact_id")
            if isinstance(response_artifact, dict)
            else None
        )
        if isinstance(artifact_id, str) and self.response_artifact_store is not None:
            artifact_status = self.response_artifact_store.status(
                artifact_id, preserve_expired=True
            )
            provider_response_artifact = {
                "artifact_id": artifact_id,
                "status": artifact_status,
                "status_source": "response_artifact_store",
                "stage": response_artifact.get("diagnostic_artifact_stage"),
                "truncated": response_artifact.get("diagnostic_artifact_truncated"),
                "response_contract": (
                    response_event.get("invocation", {}).get("response_contract")
                    if isinstance(response_event.get("invocation"), dict)
                    else None
                ),
            }
            result["provider_response_artifact"] = provider_response_artifact
            public_error = result.get("error")
            stored_error = run.error if isinstance(run.error, dict) else {}
            stored_details = (
                stored_error.get("details")
                if isinstance(stored_error.get("details"), dict)
                else {}
            )
            public_details = (
                public_error.get("details")
                if isinstance(public_error, dict)
                and isinstance(public_error.get("details"), dict)
                else None
            )
            if public_details is not None:
                # The generic Run projection inferred NOT_SAVED from the absence
                # of an Artifact ID on the failure object. The raw Provider
                # response has its own locator in the B1 audit, so expose its
                # store-backed state separately and remove only that synthetic
                # fallback. A status explicitly persisted by a failure remains
                # diagnostic-artifact metadata and is not overwritten.
                if "diagnostic_artifact_status" not in stored_details:
                    public_details.pop("diagnostic_artifact_status", None)
                public_details["provider_response_artifact_id"] = artifact_id
                public_details["provider_response_artifact_status"] = artifact_status
        result["decomposition_audit"] = events
        result["resume_available"] = False
        if run.status in {"FAILED", "CANCELLED", "INTERRUPTED_UNKNOWN"}:
            result["decomposition_result"] = "INVALID_MECHANICS"
        else:
            result["decomposition_result"] = next(
                (item["result"] for item in events if "result" in item), None
            )
        return result

    def _invoke_once(self, run, model, prompt, phase, **work):
        self._record(run.run_id, phase, "DISPATCHING", **work)
        try:
            # _invoke_stage attaches the durable Run budget to this bounded
            # context. Its default transport retry policy is not inherited.
            with default_invocation_context(budget_seconds=90.0, max_attempts=1):
                turn = self._invoke_stage(
                    model, prompt, _MECHANIC_STAGE, run.provider, run.model, run=run
                )
        except _StagedGenerationFailure as failure:
            self._record(run.run_id, phase, "FAILED", reason_code=failure.reason_code, **work)
            raise
        intent_mode = phase == "B1" and _MECHANISM_INTENT_B1_SCOPE in run.scope
        contract_version = (
            COMBAT_SKILLKIT_MECHANISM_INTENT_V2
            if intent_mode
            else _B1_SCHEMA_VERSION
            if phase == "B1"
            else _B2_SCHEMA_VERSION
            if phase == "B2"
            else prompt.response_format
        )
        audit = _stage_invocation_audit(
            _MECHANIC_STAGE,
            turn.invocation,
            provider=run.provider,
            model=run.model,
            response_contract=contract_version,
            output_token_budget=prompt.max_output_tokens,
            outcome="SUCCEEDED",
        )
        if phase in {"B1", "B2"}:
            audit["contract_version"] = contract_version
            audit["response_contract"] = contract_version
        artifact = None
        if phase == "B1":
            artifact = self._save_stage_response_artifact(
                run,
                _MECHANIC_STAGE,
                prompt.response_format,
                structured_output=turn.structured_output,
                raw_response=getattr(turn, "text", None),
                truncated=getattr(turn, "finish_reason", None) == "length",
                audit=audit,
            )
        if phase == "B1" and _LIVE_B1_SCOPE in run.scope:
            if artifact.get("diagnostic_artifact_status") != "AVAILABLE":
                self._record(
                    run.run_id,
                    phase,
                    "FAILED",
                    reason_code="B1_RESPONSE_ARTIFACT_UNAVAILABLE",
                    artifact_status=artifact.get("diagnostic_artifact_status"),
                    **work,
                )
                raise _StagedGenerationFailure(
                    code="COMBAT_SKILLKIT_RESPONSE_ARTIFACT_UNAVAILABLE",
                    stage=_MECHANIC_STAGE,
                    message="B1 响应未能安全保存；实验在此停止。",
                    reason_code="B1_RESPONSE_ARTIFACT_UNAVAILABLE",
                    details={"diagnostic_artifact_status": artifact.get("diagnostic_artifact_status")},
                )
        if phase == "B1":
            audit["diagnostic_artifact_id"] = artifact.get("diagnostic_artifact_id")
            audit["diagnostic_artifact_status"] = artifact.get("diagnostic_artifact_status")
        response_details = {"response_artifact": artifact} if artifact is not None else {}
        self._record(
            run.run_id,
            phase,
            "RESPONSE_RECEIVED",
            invocation=audit,
            **response_details,
            **work,
        )
        return dict(turn.structured_output)

    def _reject(self, run_id, phase, reason, *, issues=(), **details):
        self._record(run_id, phase, "FAILED", reason_code=reason, issues=list(issues), **details)
        raise _StagedGenerationFailure(
            code="DECOMPOSITION_STAGE_FAILED",
            stage=_MECHANIC_STAGE,
            message="The isolated decomposition stage failed.",
            reason_code=reason,
            details={"reason_code": reason, "field_errors": list(issues)},
        )

    def _generate_mechanism_intent_b1(self, run, model, concept, base):
        """Generate one semantic plan, map it locally, and stop before B2."""
        from scripts.prototype_combat_stage_b_intent import _SPATIAL_GAPS, map_intent

        source_record = next(
            (
                item
                for item in run.audits
                if item.get("attempt_kind") == "REUSED_CORE_CONCEPT"
                and item.get("source_run_id")
            ),
            None,
        )
        if source_record is None:
            self._reject(run.run_id, "B1", "MECHANISM_INTENT_STAGE_A_PROVENANCE_MISSING")

        schema = CombatSkillKitMechanismIntentV2.model_json_schema()
        frozen_bindings = _stage_a_intent_bindings(concept)
        stage_a = {
            "core_mechanic": concept.core_mechanic.model_dump(mode="json"),
            "resources": [item.model_dump(mode="json") for item in concept.resources],
            "normal_rotation": concept.normal_rotation,
            "advanced_rotation": concept.advanced_rotation,
            "team_synergy": concept.team_synergy.model_dump(mode="json"),
            "design_tradeoffs": concept.design_tradeoffs,
            "player_decision": (
                concept.player_decision.model_dump(mode="json")
                if concept.player_decision
                else None
            ),
        }
        stage_a_constraints = {}
        if _uses_echo_reference_contract(concept):
            frozen_echo = _stage_a_plan_requirements(concept).get("frozen_echo")
            if not isinstance(frozen_echo, dict):
                frozen_echo = {}
            echo_prompt = {key: frozen_echo.get(key) for key in ("resource", "window", "branch_order")}
            missing = [
                f"frozen_echo.{key}" for key, value in echo_prompt.items()
                if not isinstance(value, str) or not value.strip()
            ]
            for key in ("foldback_gap", "split_gap"):
                gap = frozen_echo.get(key)
                text = gap.get("design_intent") if isinstance(gap, dict) else None
                if not isinstance(text, str) or not text.strip():
                    missing.append(f"frozen_echo.{key}.design_intent")
                else:
                    echo_prompt[key] = text
            if missing:
                self._reject(
                    run.run_id,
                    "B1",
                    "MECHANISM_INTENT_STAGE_A_CONTRACT_INCOMPLETE",
                    issues=[_issue(path, "STAGE_A_DESIGN_INTENT_REQUIRED") for path in missing],
                )
            stage_a_constraints["frozen_echo"] = echo_prompt
        authoring_payload = {
            "contract": COMBAT_SKILLKIT_MECHANISM_INTENT_V2,
            "source_stage_a": {
                "run_id": source_record["source_run_id"],
                "sha256": source_record["source_digest"],
            },
            "original_brief": run.brief,
            "confirmed_stage_a": stage_a,
            "frozen_constraints": stage_a_constraints,
            "frozen_bindings": frozen_bindings,
            "skill_slots": list(ALL_SKILL_SLOTS),
            "spatial_gap_moments": list(_SPATIAL_GAPS),
        }
        prompt = replace(
            base,
            system_contract=_MECHANISM_INTENT_B1_SYSTEM_CONTRACT,
            authoring_payload=authoring_payload,
            invocation_purpose="stage_b_mechanism_intent_experiment",
            response_format=COMBAT_SKILLKIT_MECHANISM_INTENT_V2,
            available_tools=(),
            tool_invocation="disabled",
        )
        prompt_metrics = _prompt_measurements(prompt, model)
        schema_bytes = len(_compact_json(schema).encode("utf-8"))
        raw_intent = self._invoke_once(
            run,
            model,
            prompt,
            "B1",
            output_mode="mechanism_intent",
            schema_version=COMBAT_SKILLKIT_MECHANISM_INTENT_V2,
        )
        try:
            intent = CombatSkillKitMechanismIntentV2.model_validate(raw_intent)
        except ValidationError as error:
            self._reject(
                run.run_id,
                "B1",
                "MECHANISM_INTENT_SCHEMA_INVALID",
                issues=_safe_validation_field_errors(error),
                response_contract=COMBAT_SKILLKIT_MECHANISM_INTENT_V2,
            )

        mapping = map_intent(concept, intent, frozen_bindings=frozen_bindings)
        intent_sha256 = _content_sha256(intent.model_dump(mode="json"))
        latest = self._load_generation_run(run.run_id)
        response_event = next(
            (
                item
                for item in reversed(latest.audits)
                if item.get("phase") == "B1"
                and item.get("status") == "RESPONSE_RECEIVED"
            ),
            {},
        )
        response_artifact = response_event.get("response_artifact", {})
        planning_sources = {
            "skill_roles": {
                "designer_input": "model.roles",
                "stage_a_constraints": "confirmed_stage_a",
                "derived_fields": ["skill_roles.*.input_type", "activation_numeric_fields"],
            },
            "effect_and_trigger_intents": {"designer_input": "model.effects"},
            "resource_permissions": {
                "authoritative_input": "frozen_bindings.resources",
                "model_intents": "model.effects",
                "derived_fields": ["resource_paths.*.producer_event_ids", "consumer_event_ids"],
            },
            "state_lifecycle": {
                "designer_input": "model.states",
                "references": "model.effects.*.state_ref",
                "derived_fields": [
                    "states.*.creator_event_ids",
                    "reader_event_ids",
                    "consumer_event_ids",
                    "event_order",
                ],
            },
            "player_choices": {
                "authoritative_actions": "frozen_bindings.choices",
                "path_and_benefit": "model.choices",
                "ordered_steps": "model.choices.*.steps[*].effect_ref",
                "derived_fields": ["decision_branches.*.event_path"],
            },
            "runtime_gaps": {
                "design_intent": "model.effects or frozen_bindings.runtime_gaps",
                "known_capabilities": "existing Runtime gap catalog",
                "derived_fields": ["runtime_gaps", "gap timing_intent=null"],
            },
            "team_synergy": {
                "authoritative_input": "frozen_bindings.team_synergies",
                "model_references": "model.effects.*.team_synergy_refs",
                "derived_fields": ["support_relations"],
            },
            "feature_preservation": {
                "authoritative_ids": "frozen_bindings.features.*.feature_id",
                "designer_detail": "model.feature_bindings",
                "validation": "feature_ref values must resolve to Stage A aliases",
            },
            "event_ids_and_order": {
                "source": "deterministically derived from semantic effects and choice effect_ref order",
                "runtime_admission": "existing B1 event table and dependency validator",
            },
        }
        questions = mapping["questions"]
        self._record(
            run.run_id,
            "B1_INTENT_MAPPING",
            "COMPLETED",
            result=mapping["status"],
            response_contract=COMBAT_SKILLKIT_MECHANISM_INTENT_V2,
            response_artifact_id=response_artifact.get("diagnostic_artifact_id"),
            response_artifact_status=response_artifact.get("diagnostic_artifact_status"),
            source_stage_a={
                "run_id": source_record["source_run_id"],
                "sha256": source_record["source_digest"],
            },
            model_intent_sha256=intent_sha256,
            planning_item_sources=planning_sources,
            prompt_metrics={
                **prompt_metrics,
                "schema_bytes": schema_bytes,
            },
            event_mapping={
                "schema_valid_event_count": mapping["schema_valid_event_count"],
                "invalid_event_indices": mapping["invalid_event_indices"],
                "native_event_count": mapping["native_event_count"],
                "runtime_gap_event_count": mapping["gap_event_count"],
                "runtime_gap_capabilities": mapping["missing_capabilities"],
                "runtime_gap_provenance": mapping["runtime_gap_provenance"],
                "resource_binding_provenance": mapping["resource_binding_provenance"],
                "feature_binding_provenance": mapping["feature_binding_provenance"],
                "choice_binding_provenance": mapping["choice_binding_provenance"],
                "state_binding_provenance": mapping["state_binding_provenance"],
                "team_synergy_binding_provenance": mapping[
                    "team_synergy_binding_provenance"
                ],
                "question_count": len(questions),
                "questions": questions,
            },
            decision_risks=mapping["decision_risks"],
            mapped_plan=mapping["b1_plan"],
        )
        budget = _provider_transport_budget_projection(
            self._load_generation_run(run.run_id).audits
        )
        if budget["used"] != 1 or budget["retries"] != 0:
            self._reject(
                run.run_id,
                "B1",
                "B1_SINGLE_REQUEST_INVARIANT_FAILED",
                provider_transport_budget=budget,
            )
        result = mapping["status"]
        b1_schedule = {
            "b1": 1,
            "b2": 0,
            "b3": 0,
            "limit": budget["limit"],
            "automatic_repair": "DISABLED",
            "network_retries": 0,
            "provider_request_limit": 1,
            "mapping_result": result,
        }
        self._record(run.run_id, "B1_ONLY_SCHEDULE", "READY", **b1_schedule)
        self._finish_b1_experiment(
            run,
            plan_sha256=(
                _content_sha256(mapping["b1_plan"])
                if mapping["b1_plan"] is not None
                else None
            ),
            intent_sha256=intent_sha256,
            result=result,
            provider_transport_budget=budget,
            response_event=response_event,
        )
        return None

    def _generate_skill_stage(self, run, model, concept):
        self._set_stage_running(run.run_id, _MECHANIC_STAGE)
        base = self._build_stage_b_prompt(run, concept)
        if _MECHANISM_INTENT_B1_SCOPE in run.scope:
            return self._generate_mechanism_intent_b1(run, model, concept, base)
        source_contract = base.authoring_payload["mechanic_contract"]
        bridge_scope = base.authoring_payload.get("authoring_bridge_scope")
        allowed_events = _plan_event_rules(concept)
        schema = _b1_schema(concept, allowed_events)
        payload = {
            "phase": "B1",
            "confirmed_stage_a": concept.model_dump(mode="json"),
            "brief": run.brief,
            "character_creative_context": base.authoring_payload[
                "character_creative_context"
            ],
            "resource_bindings": source_contract["resource_bindings"],
            "stage_a_plan_requirements": _stage_a_plan_requirements(concept),
            "allowed_dependency_events": allowed_events,
            "support_event_bindings": [
                row for row in allowed_events if "support" in row["slots"]
            ],
            "state_rules": [
                "State 创建必须早于读取或消费。",
                "同一事件中创建的 State 不可被该事件读取或消费。",
                "State identity 使用 namespace=state。Resource 与 State 不可互换。",
                "event_order 只能描述实际事件或明确标记的 Runtime GAP，不得发明 Runtime event。",
                "timed/persistent State 的 expires_on_intent 必须为 null；event_bound State 必须提供合法 expires_on_intent。",
            ],
            "q_axis_constraints": source_contract["q_axis_timing"],
            "runtime_gap_policy": source_contract["runtime_gap_rule"],
            "authoring_bridge_scope": bridge_scope,
            "b1_schema": schema,
        }
        old_payload = {
            **base.authoring_payload,
            "phase": "B1",
            "confirmed_stage_a": concept.model_dump(mode="json"),
        }
        legacy_prompt = replace(
            base,
            authoring_payload=old_payload,
            invocation_purpose="stage_b_dependency_plan",
        )
        legacy_prompt_chars = _prompt_characters(
            legacy_prompt, model, legacy_full_schema=True
        )
        planning_prompt = replace(
            base,
            system_contract=_B1_SYSTEM_CONTRACT,
            authoring_payload=payload,
            invocation_purpose="stage_b_dependency_plan",
        )
        prompt_metrics = _prompt_measurements(planning_prompt, model)
        prompt_chars = prompt_metrics["total_characters"]
        raw_plan = self._invoke_once(run, model, planning_prompt, "B1")
        try:
            plan, lightweight, plan_issues = _lightweight_stage_b_plan(concept, raw_plan)
        except ValidationError as error:
            self._reject(
                run.run_id,
                "B1",
                "B1_SCHEMA_INVALID",
                issues=_safe_validation_field_errors(error),
            )
        if plan_issues:
            self._reject(
                run.run_id,
                "B1",
                "B1_PLAN_INVALID",
                issues=plan_issues,
                lightweight_plan=lightweight.model_dump(mode="json"),
            )
        serialized_plan = _compact_json(raw_plan)
        rough_token_range = _rough_token_range(serialized_plan)
        response_event = next(
            (
                item
                for item in reversed(self._load_generation_run(run.run_id).audits)
                if item.get("stage") == _AUDIT_STAGE
                and item.get("phase") == "B1"
                and item.get("status") == "RESPONSE_RECEIVED"
            ),
            {},
        )
        response_invocation = response_event.get("invocation", {})
        response_usage = (
            response_invocation.get("usage")
            if isinstance(response_invocation, dict)
            else None
        )
        live_b1_usage = (
            response_usage if _LIVE_B1_SCOPE in run.scope and isinstance(response_usage, dict)
            else None
        )
        inactive_sources = [
            {
                "field_path": edge["field_path"] + ".source_skill_slots",
                "rule_code": "PLAN_SOURCE_SLOT_UNDEFINED",
            }
            for edge in plan.findings["dependency_edges"]
            if any(
                plan.blueprint["skills"][slot]["status"] != "DEFINED"
                for slot in edge.get("source_skill_slots") or ()
            )
        ]
        if inactive_sources:
            self._reject(
                run.run_id, "B1", "B1_PLAN_INVALID", issues=inactive_sources, plan=plan.findings
            )
        plan_sha256 = _content_sha256(lightweight.model_dump(mode="json"))
        plan.findings["plan_sha256"] = plan_sha256
        self._record(
            run.run_id,
            "B1",
            "PASSED",
            plan=plan.findings,
            plan_sha256=plan_sha256,
            contract_metrics={
                "schema_version": _B1_SCHEMA_VERSION,
                "lightweight_schema_bytes": len(_compact_json(schema).encode("utf-8")),
                "full_typed_schema_bytes": len(
                    _compact_json(
                        dict(
                            response_contract_for(
                                COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1
                            ).json_schema
                        )
                    ).encode("utf-8")
                ),
                "prompt_characters": prompt_chars,
                "system_prompt_characters": prompt_metrics["system_characters"],
                "user_payload_characters": prompt_metrics["user_characters"],
                "legacy_full_typed_prompt_characters": legacy_prompt_chars,
                "prompt_character_reduction_percent": round(
                    100 * (legacy_prompt_chars - prompt_chars) / legacy_prompt_chars, 1
                ) if legacy_prompt_chars else 0,
                "structured_output_characters": len(serialized_plan),
                "rough_output_token_range": list(rough_token_range),
                "output_token_estimate_method": (
                    "CJK code points plus non-CJK characters at 1 token per 4..2 characters; not provider usage"
                ),
                "input_token_usage": (
                    live_b1_usage.get("input_tokens")
                    if live_b1_usage is not None
                    else None
                ),
                "output_token_usage": (
                    live_b1_usage.get("output_tokens")
                    if live_b1_usage is not None
                    else None
                ),
                "total_token_usage": (
                    live_b1_usage.get("total_tokens")
                    if live_b1_usage is not None
                    else None
                ),
                "output_structure": {
                    "skill_roles": len(lightweight.skill_roles),
                    "dependency_events": len(lightweight.events),
                    "resource_paths": len(lightweight.resource_paths),
                    "state_paths": len(lightweight.states),
                    "support_relations": len(lightweight.support_relations),
                    "runtime_gaps": len(lightweight.runtime_gaps),
                    "decision_branches": len(lightweight.decision_branches),
                    "feature_constraints": len(lightweight.feature_constraints),
                    "complete_skill_action_lists": 0,
                },
            },
        )

        groups = _dependency_groups(plan)
        budget = _provider_transport_budget_projection(self._load_generation_run(run.run_id).audits)
        if _B1_ONLY_SCOPE in run.scope:
            if budget["used"] != 1 or budget["retries"] != 0:
                self._reject(
                    run.run_id,
                    "B1",
                    "B1_SINGLE_REQUEST_INVARIANT_FAILED",
                    provider_transport_budget=budget,
                )
            b1_schedule = {
                "b1": 1,
                "b2": 0,
                "b3": 0,
                "planned_b2_groups": len(groups),
                "limit": budget["limit"],
                "automatic_repair": "DISABLED",
                "network_retries": 0,
                "provider_request_limit": 1,
            }
            self._record(run.run_id, "B1_ONLY_SCHEDULE", "READY", **b1_schedule)
            self._finish_b1_experiment(
                run,
                plan_sha256=plan_sha256,
                provider_transport_budget=budget,
                response_event=response_event,
            )
            return None

        headroom = budget["remaining"] - len(groups)
        schedule = {
            "groups": groups,
            "b1": budget["used"],
            "b2": len(groups),
            "b3": 0,
            "mechanic_program_group": (
                len(groups) if concept.core_mechanic.mechanic_features else None
            ),
            "limit": budget["limit"],
            "repair_headroom": min(1, max(0, headroom)),
            "unused_after_success": max(0, headroom),
            "automatic_repair": "DISABLED",
        }
        self._record(run.run_id, "SCHEDULE", "READY" if headroom >= 0 else "BLOCKED", **schedule)
        if headroom < 0:
            self._reject(run.run_id, "SCHEDULE", "INSUFFICIENT_GROUP_BUDGET")

        document = deepcopy(plan.blueprint)
        completed_skills = {}
        for index, slots in enumerate(groups, 1):
            if self._cancelled(run.run_id, "B2"):
                return None
            include_global_fields = index == len(groups)
            include_mechanic_program = (
                include_global_fields and bool(concept.core_mechanic.mechanic_features)
            )
            result = self._generate_group(
                run,
                model,
                base,
                plan,
                slots,
                index,
                completed_skills=completed_skills,
                include_mechanic_program=include_mechanic_program,
                include_global_fields=include_global_fields,
            )
            document["skills"].update(result["skills"])
            completed_skills.update(result["skills"])
            if include_global_fields:
                document["dynamic_resource_scaling_version"] = result[
                    "dynamic_resource_scaling_version"
                ]
                document["mechanism_notes"] = list(
                    dict.fromkeys(
                        [
                            *document.get("mechanism_notes", []),
                            *result["mechanism_notes"],
                        ]
                    )
                )
            if include_global_fields:
                document["mechanic_program"] = result["mechanic_program"]
        if self._cancelled(run.run_id, "B3"):
            return None
        self._finish_joint(run, concept, document)
        # The base worker stops here. C/D use supplied fixtures and local computation only.
        return None

    def _finish_b1_experiment(
        self,
        run,
        *,
        plan_sha256: str | None,
        provider_transport_budget: dict,
        response_event: dict,
        result: str = "B1_PLAN_VALIDATED",
        intent_sha256: str | None = None,
    ) -> None:
        """Persist a validated planning result without creating a SkillKit candidate."""
        invocation = response_event.get("invocation", {})
        event = {
            "stage": _AUDIT_STAGE,
            "phase": "B1_ONLY",
            "status": "SUCCEEDED",
            "result": result,
            "plan_sha256": plan_sha256,
            "intent_sha256": intent_sha256,
            "provider_calls": provider_transport_budget["used"],
            "provider_transport_budget": provider_transport_budget,
            "usage": invocation.get("usage") if isinstance(invocation, dict) else None,
            "finish_reason": (
                invocation.get("finish_reason") if isinstance(invocation, dict) else None
            ),
            "latency_ms": (
                invocation.get("latency_ms") if isinstance(invocation, dict) else None
            ),
            "automatic_repair": "DISABLED",
            "b2_dispatch": "DISABLED",
            "candidate_created": False,
        }
        with PersistenceUnitOfWork(self.database_path, transaction_mode="IMMEDIATE") as unit:
            latest = _get_generation_run(unit, run.run_id)
            stage_status = dict(latest.stage_status)
            stage_status.update(
                core_concept="SUCCEEDED",
                skill_mechanics="SUCCEEDED",
            )
            unit.combat_skillkit_generation_runs.update(
                run.run_id,
                expected_revision=latest.revision,
                expected_cancel_requested=False,
                status="SUCCEEDED",
                current_stage=_MECHANIC_STAGE,
                stage_status=stage_status,
                audits=[*latest.audits, event],
                skill_proposal=None,
                final_kit=None,
            )

    def _cancelled(self, run_id, phase):
        if not self._load_generation_run(run_id).cancel_requested:
            return False
        self._record(run_id, phase, "CANCELLED_BEFORE_NEXT_STEP")
        self._finish_generation_cancelled(run_id, provider_call_status="NOT_CALLED")
        return True

    def _generate_group(
        self,
        run,
        model,
        base,
        plan,
        slots,
        index,
        *,
        completed_skills,
        include_mechanic_program,
        include_global_fields,
    ):
        group_plan = _group_plan_projection(plan, slots)
        group_edges = [
            edge
            for edge in plan.findings["dependency_edges"]
            if edge["slot"] in slots
        ]
        linked_completed_slots = {
            source_slot
            for edge in group_edges
            for source_slot in edge.get("source_skill_slots") or ()
            if source_slot in completed_skills
        }
        if include_mechanic_program:
            linked_completed_slots.update(completed_skills)
        existing_notes = list(plan.blueprint.get("mechanism_notes", []))
        mechanism_notes_remaining = 24 - len(existing_notes)
        if mechanism_notes_remaining < 0:
            self._reject(run.run_id, "B2", "B1_MECHANISM_NOTE_LIMIT_EXCEEDED")
        schema = _group_response_schema(
            slots,
            include_mechanic_program=include_mechanic_program,
            include_global_fields=include_global_fields,
            mechanism_notes_remaining=mechanism_notes_remaining,
        )
        payload = {
            "phase": "B2",
            "slots": slots,
            "group_schema": schema,
            "group_root_keys": _group_root_keys(schema),
            "brief": run.brief,
            "character_creative_context": base.authoring_payload[
                "character_creative_context"
            ],
            "stage_a_summary": base.authoring_payload["core_concept"],
            "group_plan": group_plan,
            "typed_action_contract": _typed_action_contract(plan.concept, slots),
            "dependency_edges": group_edges,
            "frozen_bindings": _expected_binding_snapshot(plan, slots),
            "completed_skill_summaries": _completed_skill_summaries(
                completed_skills, linked_completed_slots
            ),
            "requires_mechanic_program": include_mechanic_program,
            "global_fields_required": include_global_fields,
            "mechanic_program_requirements": (
                {
                    "feature_ids": list(plan.concept.core_mechanic.mechanic_features),
                    "feature_constraints": [
                        item.model_dump(mode="json")
                        for item in _B1DependencyPlan.model_validate(
                            plan.findings["lightweight_plan"]
                        ).feature_constraints
                    ],
                }
                if include_mechanic_program
                else None
            ),
            "existing_mechanism_notes": existing_notes,
            "mechanism_notes_remaining": mechanism_notes_remaining,
        }
        prompt = replace(
            base,
            system_contract=_B2_SYSTEM_CONTRACT,
            authoring_payload=payload,
            invocation_purpose="stage_b_skill_group",
        )
        prompt_metrics = _prompt_measurements(prompt, model)
        work = {
            "group": index,
            "slots": slots,
            "includes_mechanic_program": include_mechanic_program,
            "includes_global_fields": include_global_fields,
            "response_contract": _B2_SCHEMA_VERSION,
            "system_prompt_characters": prompt_metrics["system_characters"],
            "user_payload_characters": prompt_metrics["user_characters"],
            "request_characters": prompt_metrics["total_characters"],
            "group_schema_bytes": len(_compact_json(schema).encode("utf-8")),
            "full_typed_schema_bytes": len(
                _compact_json(
                    dict(
                        response_contract_for(
                            COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1
                        ).json_schema
                    )
                ).encode("utf-8")
            ),
        }
        reply = self._invoke_once(run, model, prompt, "B2", **work)
        if isinstance(reply, dict) and set(reply) == {"plan_revision_required"}:
            try:
                revision = _B2PlanRevision.model_validate(
                    reply["plan_revision_required"]
                )
            except ValidationError as error:
                self._reject(
                    run.run_id,
                    "B2",
                    "GROUP_SCHEMA_INVALID",
                    issues=_safe_validation_field_errors(error),
                    **work,
                )
            self._reject(
                run.run_id,
                "B2",
                "PLAN_REVISION_REQUIRED",
                revision_proposal={
                    "status": "REVIEW_REQUIRED",
                    "source": "B2_MODEL",
                    "slots": slots,
                    "plan_sha256": plan.findings["plan_sha256"],
                    "reason": revision.reason,
                    "field_paths": revision.field_paths,
                },
                group_slots=slots,
                **work,
            )

        expected_keys = set(_group_root_keys(schema))
        actual_keys = set(reply) if isinstance(reply, dict) else set()
        if actual_keys != expected_keys:
            self._reject(
                run.run_id,
                "B2",
                "GROUP_SLOT_SCOPE_INVALID",
                expected_root_keys=sorted(expected_keys),
                actual_root_keys=sorted(str(key) for key in actual_keys),
                group_slots=slots,
                **work,
            )
        if not isinstance(reply["skills"], dict) or set(reply["skills"]) != set(slots):
            self._reject(
                run.run_id,
                "B2",
                "GROUP_SLOT_SCOPE_INVALID",
                expected_slots=sorted(slots),
                actual_slots=sorted(reply["skills"]) if isinstance(reply["skills"], dict) else [],
                group_slots=slots,
                **work,
            )

        if "support" in slots:
            support = reply["skills"]["support"]
            if support.get("input_type") != "support_switch":
                self._reject(
                    run.run_id,
                    "B2",
                    "SUPPORT_SWITCH_INPUT_REQUIRED",
                    issues=[_issue("skills.support.input_type", "SUPPORT_SWITCH_INPUT_REQUIRED")],
                    **work,
                )
            support_actions = [
                *support.get("actions", []),
                *(
                    action
                    for mode in support.get("modes", [])
                    for action in mode.get("actions", [])
                ),
            ]
            if not any(action.get("timing_intent") == "support_entry" for action in support_actions):
                self._reject(
                    run.run_id,
                    "B2",
                    "SUPPORT_LEGAL_SWITCH_EVENT_REQUIRED",
                    issues=[_issue("skills.support.actions", "SUPPORT_LEGAL_SWITCH_EVENT_REQUIRED")],
                    **work,
                )
        for slot, raw_skill in reply["skills"].items():
            if raw_skill.get("activation_cost_mode") == "FREE":
                actions = [
                    *raw_skill.get("actions", []),
                    *(
                        action
                        for mode in raw_skill.get("modes", [])
                        for action in mode.get("actions", [])
                    ),
                ]
                if (
                    {"cooldown_seconds", "charges"}.intersection(
                        raw_skill.get("numeric_fields", [])
                    )
                    or any(
                        action.get("kind") == "resource_spend"
                        and action.get("timing_intent") == "activation"
                        for action in actions
                    )
                ):
                    self._reject(
                        run.run_id,
                        "B2",
                        "FREE_ACTIVATION_CONFLICT",
                        issues=[_issue(f"skills.{slot}.activation_cost_mode", "FREE_ACTIVATION_CONFLICT")],
                        **work,
                    )
        normalized, operations = normalize_stage_b_response_v2(
            {"schema_version": base.response_format, **reply},
            plan.concept,
        )
        try:
            skills = _GROUP_SKILLS.validate_python(normalized["skills"])
            mechanic_program = (
                _MECHANIC_PROGRAM.validate_python(normalized["mechanic_program"])
                if include_mechanic_program
                else None
            )
        except ValidationError as error:
            self._reject(
                run.run_id,
                "B2",
                "GROUP_SCHEMA_INVALID",
                issues=_safe_validation_field_errors(error),
                **work,
            )
        drafts = {slot: skill.model_dump(mode="json") for slot, skill in skills.items()}

        if "q" in slots:
            axis_issues = stage_b_q_axis_binding_issues(skills["q"])
            if axis_issues:
                self._reject(
                    run.run_id,
                    "B2",
                    "Q_AXIS_PREREQUISITES_MISSING",
                    issues=axis_issues,
                    **work,
                )

        expected = _expected_binding_snapshot(plan, slots)
        revised = {
            slot: {
                "status": drafts[slot]["status"],
                "role_in_loop": drafts[slot]["role_in_loop"],
                **_actual_binding_snapshot(drafts[slot], expected[slot]["events"]),
            }
            for slot in slots
        }
        remapped = [
            slot
            for slot in slots
            if _maps_planned_gap(drafts[slot], plan.blueprint["skills"][slot])
        ]
        changed = []
        binding_issues = []
        for slot in slots:
            slot_issue_start = len(binding_issues)
            planned = expected[slot]
            actual = revised[slot]
            if planned["status"] != actual["status"] or planned["role_in_loop"] != actual["role_in_loop"]:
                binding_issues.append(_issue(f"skills.{slot}", "SKILL_ROLE_CHANGED"))
            if planned["input_type"] != actual["input_type"]:
                binding_issues.append(_issue(f"skills.{slot}.input_type", "INPUT_TYPE_PLAN_CHANGED"))
            if planned["activation_cost_mode"] != actual["activation_cost_mode"]:
                binding_issues.append(_issue(f"skills.{slot}.activation_cost_mode", "ACTIVATION_COST_PLAN_CHANGED"))
            if not set(planned["activation_numeric_fields"]).issubset(actual["numeric_fields"]):
                binding_issues.append(_issue(f"skills.{slot}.numeric_fields", "ACTIVATION_NUMERIC_FIELD_MISSING"))
            planned_modes = planned["mode_constraints"]
            actual_modes = actual["modes"]
            if [mode["name"] for mode in planned_modes] != [mode["name"] for mode in actual_modes] or any(
                expected_mode["condition"] != actual_mode["condition"]
                or not set(expected_mode["required_numeric_fields"]).issubset(actual_mode["numeric_fields"])
                for expected_mode, actual_mode in zip(planned_modes, actual_modes, strict=False)
            ):
                binding_issues.append(_issue(f"skills.{slot}.modes", "MODE_PLAN_CHANGED"))
            if _compact_json(planned["events"]) != _compact_json(actual["events"]):
                binding_issues.append(_issue(f"skills.{slot}.actions", "SHARED_BINDING_CHANGED"))
            if len(binding_issues) > slot_issue_start or slot in remapped:
                changed.append(slot)
        if changed:
            self._reject(
                run.run_id,
                "B2",
                "PLAN_REVISION_REQUIRED",
                revision_proposal={
                    "status": "REVIEW_REQUIRED",
                    "slots": changed,
                    "plan_sha256": plan.findings["plan_sha256"],
                    "before": {slot: expected[slot] for slot in changed},
                    "proposed": {slot: revised[slot] for slot in changed},
                    "runtime_gap_mapped_slots": remapped,
                    "field_errors": [
                        issue
                        for issue in binding_issues
                        if any(issue["field_path"].startswith(f"skills.{slot}") for slot in changed)
                    ],
                },
                **work,
            )

        global_version = reply.get("dynamic_resource_scaling_version")
        global_notes = reply.get("mechanism_notes") if include_global_fields else []
        if include_global_fields:
            if global_version not in {None, "dynamic_resource_scaling_v1"}:
                self._reject(
                    run.run_id,
                    "B2",
                    "GROUP_GLOBAL_CONTRACT_INVALID",
                    issues=[_issue("dynamic_resource_scaling_version", "DYNAMIC_RESOURCE_VERSION_UNSUPPORTED")],
                    **work,
                )
            if not isinstance(global_notes, list) or len(global_notes) > mechanism_notes_remaining or any(
                not isinstance(note, str) or not note.strip() or len(note) > 500
                for note in global_notes
            ):
                self._reject(
                    run.run_id,
                    "B2",
                    "GROUP_GLOBAL_CONTRACT_INVALID",
                    issues=[_issue("mechanism_notes", "MECHANISM_NOTE_INVALID")],
                    **work,
                )
            combined_notes = [
                *plan.blueprint.get("mechanism_notes", []),
                *global_notes,
            ]
            all_skills = {
                **plan.blueprint["skills"],
                **completed_skills,
                **drafts,
            }
            final_group_projection = {
                "schema_version": COMBAT_SKILLKIT_MECHANIC_INTENT_IR_V1,
                "dynamic_resource_scaling_version": global_version,
                "skills": all_skills,
                "states": plan.blueprint["states"],
                "mechanism_notes": combined_notes,
                "mechanic_program": (
                    mechanic_program.model_dump(mode="json") if mechanic_program else None
                ),
            }
            try:
                CombatSkillKitMechanicIntentIRV1.model_validate(final_group_projection)
            except ValidationError as error:
                self._reject(
                    run.run_id,
                    "B2",
                    "GROUP_GLOBAL_CONTRACT_INVALID",
                    issues=_safe_validation_field_errors(error),
                    **work,
                )
        self._record(run.run_id, "B2", "PASSED", normalization=operations, **work)
        result = {
            "skills": drafts,
            "mechanic_program": (
                mechanic_program.model_dump(mode="json") if mechanic_program else None
            ),
        }
        if include_global_fields:
            result.update(
                dynamic_resource_scaling_version=global_version,
                mechanism_notes=global_notes,
            )
        return result

    def _finish_joint(self, run, concept, document):
        missing_global_fields = {
            "dynamic_resource_scaling_version",
            "mechanism_notes",
        } - set(document)
        if missing_global_fields:
            self._reject(
                run.run_id,
                "B3",
                "GROUP_GLOBAL_FIELDS_MISSING",
                issues=[
                    _issue(field, "GROUP_GLOBAL_FIELDS_MISSING")
                    for field in sorted(missing_global_fields)
                ],
            )
        try:
            _validate_confirmed_identity(concept, run.base_kit)
        except CreativeIRValidationError as error:
            self._reject(
                run.run_id,
                "B3",
                error.reason_code,
                issues=[
                    {"field_path": path, "rule_code": error.reason_code}
                    for path in error.field_paths
                ],
            )
        result = validate_joint(concept, document)
        if result["status"] == "INVALID":
            self._reject(run.run_id, "B3", "JOINT_VALIDATION_FAILED", issues=result["issues"])
        mechanics = result["mechanics"]
        runtime = result["runtime"]
        kit = None
        verification = None
        compiled = False
        if result["status"] == "MECHANICS_COMPILABLE":
            if self._numeric_fixture is None:
                self._reject(run.run_id, "B3", "ISOLATED_NUMERIC_FIXTURE_REQUIRED")
            try:
                kit = compile_creative_ir_to_skillkit_v2(
                    concept, mechanics, self._numeric_fixture, base_kit=run.base_kit
                )
            except CreativeIRValidationError as error:
                self._reject(
                    run.run_id,
                    "B3",
                    error.reason_code,
                    issues=[
                        {"field_path": path, "rule_code": error.reason_code}
                        for path in error.field_paths
                    ],
                )
            compiled = True
            runtime = kit.validation_metadata["mechanism_execution"]
            verification = verify_mechanism(kit, _replay_mechanism_scenario)
            if self._scenario_fixture is not None and not verification["capability_gaps"]:
                kit.validation_metadata["mechanism_scenarios"] = [
                    scenario_evidence(kit, self._scenario_fixture)
                ]
                verification = verify_mechanism(kit, _replay_mechanism_scenario)
            if verification["status"] == "EXECUTION_FAILED":
                self._reject(run.run_id, "B3", "RUNTIME_SCENARIO_FAILED", verification=verification)
        executable = bool(
            verification and verification["verified"] and not runtime["capability_gaps"]
        )
        outcome = "EXECUTABLE_PASS" if executable else "DESIGN_PROPOSAL_WITH_GAPS"
        event = {
            "stage": _AUDIT_STAGE,
            "phase": "B3",
            "status": "PASSED",
            "result": outcome,
            "runtime": runtime,
            "verification": verification,
            "numeric_compile_attempted": compiled,
            "provider_calls": 0,
        }
        if compiled and not executable:
            event["reason_code"] = (
                "RUNTIME_CAPABILITY_GAP"
                if verification["capability_gaps"]
                else "RUNTIME_EVIDENCE_INCOMPLETE"
            )
        with PersistenceUnitOfWork(self.database_path, transaction_mode="IMMEDIATE") as unit:
            latest = _get_generation_run(unit, run.run_id)
            stages = {
                **latest.stage_status,
                _MECHANIC_STAGE: "SUCCEEDED",
                "human_review": "REVIEW_REQUIRED",
            }
            if executable:
                stages.update(compile="SUCCEEDED", mechanism_validation="SUCCEEDED")
            unit.combat_skillkit_generation_runs.update(
                run.run_id,
                expected_revision=latest.revision,
                expected_cancel_requested=False,
                status="SUCCEEDED",
                current_stage="human_review",
                stage_status=stages,
                audits=[*latest.audits, event],
                skill_proposal=mechanics.model_dump(mode="json"),
                final_kit=kit.model_dump(mode="json") if executable else None,
            )


class _MechanismIntentRevisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    source_identity: dict[str, str]
    base_revision_id: str | None = None
    base_candidate_sha256: str
    approved_paths: list[str] = Field(min_length=1, max_length=32)
    operations: list[dict[str, Any]] = Field(min_length=1, max_length=32)
    human_confirmed: bool


class _MechanismIntentHandoffRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    revision_id: str
    candidate_sha256: str
    human_confirmed: bool


class _MechanismIntentRevisionStore:
    """Append-only, DPAPI-protected revisions separate from the original Run DB."""

    def __init__(self, path: Path, protector: Any) -> None:
        self.path = path
        self._protector = protector
        if path.is_symlink():
            raise ValueError("Revision ledger cannot be a symbolic link.")
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS mechanism_intent_revisions (
                    revision_id TEXT PRIMARY KEY,
                    source_run_id TEXT NOT NULL,
                    version INTEGER NOT NULL,
                    parent_revision_id TEXT,
                    candidate_sha256 TEXT NOT NULL,
                    validation_status TEXT NOT NULL,
                    source_identity_json TEXT NOT NULL,
                    payload_ciphertext TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(source_run_id, version)
                );
                CREATE INDEX IF NOT EXISTS mechanism_intent_revision_source
                    ON mechanism_intent_revisions(source_run_id, version);
                CREATE TABLE IF NOT EXISTS mechanism_intent_handoffs (
                    handoff_id TEXT PRIMARY KEY,
                    source_run_id TEXT NOT NULL,
                    source_revision_id TEXT NOT NULL,
                    candidate_sha256 TEXT NOT NULL,
                    handoff_status TEXT NOT NULL,
                    payload_ciphertext TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS mechanism_intent_handoff_source
                    ON mechanism_intent_handoffs(source_run_id, created_at);
                """
            )

    def _seal(self, payload: Mapping[str, Any]) -> str:
        serialized = json.dumps(
            payload,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        )
        return self._protector.protect(serialized)

    def _open(self, ciphertext: str) -> dict[str, Any]:
        try:
            payload = json.loads(self._protector.unprotect(ciphertext))
        except Exception:
            raise ValueError("The protected revision payload cannot be opened.") from None
        if not isinstance(payload, dict):
            raise ValueError("The protected revision payload is malformed.")
        return payload

    def save_revision(
        self,
        *,
        source_run_id: str,
        parent_revision_id: str | None,
        candidate_sha256: str,
        validation_status: str,
        source_identity: Mapping[str, str],
        payload: Mapping[str, Any],
    ) -> dict[str, Any]:
        sealed = self._seal(payload)
        created_at = datetime.now(timezone.utc).isoformat()
        revision_id = uuid4().hex
        with closing(sqlite3.connect(self.path, timeout=5, isolation_level=None)) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("BEGIN IMMEDIATE")
            try:
                current = connection.execute(
                    """
                    SELECT COALESCE(MAX(version), 0) AS current_version
                    FROM mechanism_intent_revisions WHERE source_run_id=?
                    """,
                    (source_run_id,),
                ).fetchone()
                version = int(current["current_version"]) + 1
                connection.execute(
                    """
                    INSERT INTO mechanism_intent_revisions(
                        revision_id, source_run_id, version, parent_revision_id,
                        candidate_sha256, validation_status, source_identity_json,
                        payload_ciphertext, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        revision_id,
                        source_run_id,
                        version,
                        parent_revision_id,
                        candidate_sha256,
                        validation_status,
                        json.dumps(
                            dict(source_identity),
                            ensure_ascii=False,
                            separators=(",", ":"),
                            allow_nan=False,
                        ),
                        sealed,
                        created_at,
                    ),
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return {
            "revision_id": revision_id,
            "source_run_id": source_run_id,
            "version": version,
            "parent_revision_id": parent_revision_id,
            "candidate_sha256": candidate_sha256,
            "validation_status": validation_status,
            "created_at": created_at,
        }

    def list_revisions(self, source_run_id: str) -> list[dict[str, Any]]:
        with closing(sqlite3.connect(self.path)) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                """
                SELECT revision_id, source_run_id, version, parent_revision_id,
                       candidate_sha256, validation_status, created_at
                FROM mechanism_intent_revisions
                WHERE source_run_id=? ORDER BY version
                """,
                (source_run_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def load_revision(self, source_run_id: str, revision_id: str) -> dict[str, Any]:
        from scripts.prototype_combat_stage_b_intent import _canonical_document_sha256

        with closing(sqlite3.connect(self.path)) as connection:
            connection.row_factory = sqlite3.Row
            row = connection.execute(
                """
                SELECT revision_id, source_run_id, version, parent_revision_id,
                       candidate_sha256, validation_status, source_identity_json,
                       payload_ciphertext, created_at
                FROM mechanism_intent_revisions
                WHERE source_run_id=? AND revision_id=?
                """,
                (source_run_id, revision_id),
            ).fetchone()
        if row is None:
            raise WebApplicationError(
                "MECHANISM_INTENT_REVISION_NOT_FOUND",
                "未找到该 B1 局部修订版本。",
                status_code=404,
                stage="skill_mechanics",
                retryable=False,
            )
        metadata = {
            key: row[key]
            for key in (
                "revision_id",
                "source_run_id",
                "version",
                "parent_revision_id",
                "candidate_sha256",
                "validation_status",
                "created_at",
            )
        }
        metadata["source_identity"] = json.loads(row["source_identity_json"])
        metadata["payload"] = self._open(row["payload_ciphertext"])
        if _canonical_document_sha256(metadata["payload"].get("candidate", {})) != row[
            "candidate_sha256"
        ]:
            raise ValueError("The saved revision fingerprint does not match its candidate.")
        return metadata

    def save_handoff(
        self,
        *,
        handoff_id: str,
        source_run_id: str,
        source_revision_id: str,
        candidate_sha256: str,
        payload: Mapping[str, Any],
    ) -> dict[str, Any]:
        created_at = datetime.now(timezone.utc).isoformat()
        with closing(sqlite3.connect(self.path, timeout=5, isolation_level=None)) as connection:
            connection.execute("BEGIN IMMEDIATE")
            try:
                connection.execute(
                    """
                    INSERT INTO mechanism_intent_handoffs(
                        handoff_id, source_run_id, source_revision_id, candidate_sha256,
                        handoff_status, payload_ciphertext, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        handoff_id,
                        source_run_id,
                        source_revision_id,
                        candidate_sha256,
                        "PREPARED_FOR_B2_REVIEW",
                        self._seal(payload),
                        created_at,
                    ),
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
        return {
            "handoff_id": handoff_id,
            "source_run_id": source_run_id,
            "source_revision_id": source_revision_id,
            "candidate_sha256": candidate_sha256,
            "handoff_status": "PREPARED_FOR_B2_REVIEW",
            "created_at": created_at,
        }

    def list_handoffs(self, source_run_id: str) -> list[dict[str, Any]]:
        with closing(sqlite3.connect(self.path)) as connection:
            connection.row_factory = sqlite3.Row
            rows = connection.execute(
                """
                SELECT handoff_id, source_run_id, source_revision_id, candidate_sha256,
                       handoff_status, created_at
                FROM mechanism_intent_handoffs
                WHERE source_run_id=? ORDER BY created_at, handoff_id
                """,
                (source_run_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def load_handoff(self, source_run_id: str, handoff_id: str) -> dict[str, Any]:
        with closing(sqlite3.connect(self.path)) as connection:
            connection.row_factory = sqlite3.Row
            row = connection.execute(
                """
                SELECT handoff_id, source_run_id, source_revision_id, candidate_sha256,
                       handoff_status, payload_ciphertext, created_at
                FROM mechanism_intent_handoffs
                WHERE source_run_id=? AND handoff_id=?
                """,
                (source_run_id, handoff_id),
            ).fetchone()
        if row is None:
            raise WebApplicationError(
                "MECHANISM_INTENT_HANDOFF_NOT_FOUND",
                "未找到该 B2 交接候选。",
                status_code=404,
                stage="skill_mechanics",
                retryable=False,
            )
        result = {
            key: row[key]
            for key in (
                "handoff_id",
                "source_run_id",
                "source_revision_id",
                "candidate_sha256",
                "handoff_status",
                "created_at",
            )
        }
        result["payload"] = self._open(row["payload_ciphertext"])
        return result


class _IsolatedMechanismIntentRevisionService:
    """Read an isolated failed Run and version edits without writing to that Run."""

    def __init__(
        self,
        scratch: Path,
        stage_a_snapshot: Path,
        artifact_store: StageResponseArtifactStore,
        revision_protector: Any,
    ) -> None:
        scratch = scratch.resolve(strict=True)
        temp_root = Path(gettempdir()).resolve()
        if scratch == temp_root or not scratch.is_relative_to(temp_root):
            raise ValueError("B1 revision review requires a dedicated temporary directory.")
        if any(
            os.environ.get(key)
            for key in (
                "GAME_AI_AGENT_DB_WATERMARK_PATH",
                "GAME_AI_AGENT_DB_FILE_IDENTITY",
                "GAME_AI_AGENT_DB_BACKUP_DIRECTORY",
            )
        ):
            raise ValueError("Managed Studio database settings must be absent in the review process.")
        self.scratch = scratch
        self.database = scratch / "isolated-stage-b.sqlite3"
        if not self.database.is_file() or self.database.is_symlink():
            raise ValueError("A saved isolated Stage B Run database is required.")
        self.stage_a_snapshot = stage_a_snapshot.resolve(strict=True)
        if not self.stage_a_snapshot.is_file():
            raise ValueError("The read-only Stage A backup is unavailable.")
        self.artifact_store = artifact_store
        artifact_root = artifact_store.root.resolve(strict=True)
        if not artifact_root.is_relative_to(scratch) or artifact_root.name != "artifacts":
            raise ValueError("The response Artifact store must stay under the isolated Run directory.")
        self.revisions = _MechanismIntentRevisionStore(
            scratch / "v6-b1-mechanism-intent-revisions.sqlite3",
            revision_protector,
        )

    def _fail(self, code: str, message: str, status: int = 409):
        raise WebApplicationError(
            code,
            message,
            status_code=status,
            stage="skill_mechanics",
            retryable=False,
        )

    def load_run_context(self, run_id: str) -> dict[str, Any]:
        if not isinstance(run_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", run_id):
            self._fail("DECOMPOSITION_RUN_NOT_FOUND", "Run ID 格式无效。", 404)
        database_uri = self.database.resolve(strict=True).as_uri() + "?mode=ro&immutable=1"
        with closing(sqlite3.connect(database_uri, uri=True)) as connection:
            connection.row_factory = sqlite3.Row
            row = connection.execute(
                """
                SELECT run_id, character_id, source_fingerprint, provider, model, scope_json,
                       status, current_stage, core_proposal_json, error_json, audit_json,
                       revision, created_at, updated_at
                FROM combat_skillkit_generation_runs WHERE run_id=?
                """,
                (run_id,),
            ).fetchone()
        if row is None:
            self._fail("DECOMPOSITION_RUN_NOT_FOUND", "没有找到该隔离 B1 Run。", 404)
        record = dict(row)
        try:
            scope = json.loads(record["scope_json"])
            audits = json.loads(record["audit_json"])
            source_event = next(
                item
                for item in audits
                if isinstance(item, dict)
                and item.get("attempt_kind") == "REUSED_CORE_CONCEPT"
                and item.get("provider_call_status") == "NOT_CALLED"
            )
            response_event = next(
                item
                for item in reversed(audits)
                if isinstance(item, dict)
                and item.get("stage") == _AUDIT_STAGE
                and item.get("phase") == "B1"
                and item.get("status") == "RESPONSE_RECEIVED"
            )
            response_artifact = response_event["response_artifact"]
            artifact_id = response_artifact["diagnostic_artifact_id"]
            invocation = response_event["invocation"]
            source_run_id = source_event["source_run_id"]
        except (KeyError, StopIteration, TypeError, json.JSONDecodeError):
            self._fail(
                "MECHANISM_INTENT_SOURCE_AUDIT_INVALID",
                "该 Run 缺少可验证的 Stage A 来源或 B1 Artifact 审计记录。",
            )
        if (
            _MECHANISM_INTENT_B1_SCOPE not in scope
            or invocation.get("response_contract") != COMBAT_SKILLKIT_MECHANISM_INTENT_V2
            or record["current_stage"] != _MECHANIC_STAGE
        ):
            self._fail(
                "MECHANISM_INTENT_RUN_CONTRACT_MISMATCH",
                "该 Run 不是使用 V2 Mechanism Intent 的隔离 B1 Run。",
            )
        try:
            source = read_stage_a_reference(self.stage_a_snapshot, source_run_id)
            stored_concept = CombatSkillKitConceptIRV2.model_validate_json(
                record["core_proposal_json"]
            )
        except (OSError, sqlite3.Error, ValidationError, ValueError):
            self._fail(
                "B1_STAGE_A_REFERENCE_INVALID",
                "来源 Stage A 无法从指定只读 Studio 备份中验证。",
            )
        source_hash = _content_sha256(stored_concept.model_dump(mode="json"))
        if (
            source_hash != source["stage_a_sha256"]
            or source_event.get("source_digest") != source_hash
            or source["source_fingerprint"] != record["source_fingerprint"]
        ):
            self._fail(
                "B1_STAGE_A_FINGERPRINT_MISMATCH",
                "Run、Artifact 来源审计和 Stage A 备份的指纹不一致。",
            )
        try:
            from scripts.prototype_combat_stage_b_intent import diagnose_v2_artifact

            artifact_path = self.artifact_store.root / f"{artifact_id}.dpapi"
            diagnosis = diagnose_v2_artifact(
                self.stage_a_snapshot,
                artifact_path,
                run_id,
                artifact_store=self.artifact_store,
            )
        except (OSError, StageResponseArtifactError, ValidationError, ValueError):
            self._fail(
                "B1_RESPONSE_ARTIFACT_UNAVAILABLE",
                "无法从隔离 DPAPI Artifact 重载原始 B1 响应；历史 Run 保持不变。",
            )
        if diagnosis["source_identity"]["stage_a_sha256"] != source_hash:
            self._fail(
                "B1_STAGE_A_FINGERPRINT_MISMATCH",
                "响应 Artifact 与来源 Stage A 指纹不匹配。",
            )
        return {
            "record": record,
            "scope": scope,
            "audits": audits,
            "source_event": source_event,
            "response_event": response_event,
            "source": source,
            "diagnosis": diagnosis,
        }

    @staticmethod
    def _validation_status(diagnosis: Mapping[str, Any]) -> str:
        if diagnosis.get("formal_validation") != "SCHEMA_VALID":
            return "SCHEMA_INVALID"
        mapping = diagnosis.get("mapping")
        if not isinstance(mapping, dict):
            return "SCHEMA_INVALID"
        status = mapping.get("status")
        if status in {"NEEDS_DECISION", "READY_FOR_B2_WITH_GAPS", "READY_FOR_B2"}:
            return status
        return "NEEDS_DECISION"

    def _revalidate(self, context: Mapping[str, Any], candidate: Mapping[str, Any]) -> dict[str, Any]:
        from scripts.prototype_combat_stage_b_intent import diagnose_v2_intent_document

        diagnosis = diagnose_v2_intent_document(
            context["source"]["concept"],
            candidate,
            source_identity=context["diagnosis"]["source_identity"],
            artifact=context["diagnosis"]["artifact"],
        )
        return {
            "status": self._validation_status(diagnosis),
            "formal_validation": diagnosis["formal_validation"],
            "json_schema_valid": diagnosis["json_schema_valid"],
            "pydantic_valid": diagnosis["pydantic_valid"],
            "mapping_status": diagnosis["mapping_status"],
            "issues": diagnosis["issues"],
            "root_cause_groups": diagnosis["root_cause_groups"],
            "revision_items": diagnosis["revision_items"],
            "mapping": diagnosis["mapping"],
        }

    def public_diagnosis(self, run_id: str) -> dict[str, Any]:
        context = self.load_run_context(run_id)
        report = context["diagnosis"]
        source = context["source"]
        intent = report["original_document"]
        return {
            "schema_version": "combat_skillkit_mechanism_intent_revision_workspace_v1",
            "source_run": {
                "run_id": run_id,
                "status": context["record"]["status"],
                "revision": context["record"]["revision"],
                "provider": context["record"]["provider"],
                "model": context["record"]["model"],
                "created_at": context["record"]["created_at"],
                "updated_at": context["record"]["updated_at"],
            },
            "source_identity": report["source_identity"],
            "artifact": report["artifact"],
            "formal_validation": report["formal_validation"],
            "mapping_status": report["mapping_status"],
            "validation_status": self._validation_status(report),
            "provider_requests": 0,
            "diagnostic_only": True,
            "issues": report["issues"],
            "root_cause_groups": report["root_cause_groups"],
            "revision_items": report["revision_items"],
            "intent": {
                "roles": intent.get("roles", {}),
                "effects": intent.get("effects", []),
                "states": intent.get("states", []),
                "choices": intent.get("choices", []),
                "feature_bindings": intent.get("feature_bindings", []),
            },
            "frozen_bindings": _stage_a_intent_bindings(source["concept"]),
            "q_modes": intent.get("roles", {}).get("q", {}).get("modes", []),
            "allowed_moments": next(
                item["enum"]
                for item in CombatSkillKitMechanismIntentV2.model_json_schema()["$defs"][
                    "_EffectV2"
                ]["properties"]["when"]["anyOf"]
                if "enum" in item
            ),
            "revisions": self.revisions.list_revisions(run_id),
            "handoffs": self.revisions.list_handoffs(run_id),
        }

    def create_revision(self, run_id: str, request: _MechanismIntentRevisionRequest) -> dict[str, Any]:
        from scripts.prototype_combat_stage_b_intent import (
            _LOCAL_REVISION_SCHEMA,
            LocalIntentRevisionConflict,
            apply_manual_v2_revision,
        )

        context = self.load_run_context(run_id)
        report = context["diagnosis"]
        source_identity = report["source_identity"]
        if request.human_confirmed is not True:
            self._fail("MECHANISM_INTENT_REVISION_CONFIRMATION_REQUIRED", "请先明确确认这批局部修改。", 400)
        if request.source_identity != source_identity:
            self._fail("MECHANISM_INTENT_REVISION_SOURCE_STALE", "来源 Artifact 或 Stage A 指纹已变化，请重新读取诊断。")
        operation_paths = [operation.get("path") for operation in request.operations]
        if (
            any(not isinstance(path, str) for path in operation_paths)
            or len(set(operation_paths)) != len(operation_paths)
            or set(request.approved_paths) != set(operation_paths)
        ):
            self._fail(
                "MECHANISM_INTENT_REVISION_APPROVAL_SCOPE_MISMATCH",
                "批准路径必须与本次修改路径逐项完全一致。",
                400,
            )

        base_document = report["original_document"]
        parent_revision_id = request.base_revision_id
        if parent_revision_id is not None:
            parent = self.revisions.load_revision(run_id, parent_revision_id)
            if parent["source_identity"] != source_identity:
                self._fail(
                    "MECHANISM_INTENT_REVISION_SOURCE_STALE",
                    "父修订来源与当前 Artifact 不一致。",
                )
            if parent["candidate_sha256"] != request.base_candidate_sha256:
                self._fail(
                    "MECHANISM_INTENT_REVISION_BASE_STALE",
                    "父修订内容已变化，请重新读取该修订。",
                )
            base_document = parent["payload"]["candidate"]
        elif request.base_candidate_sha256 != source_identity["response_sha256"]:
            self._fail(
                "MECHANISM_INTENT_REVISION_BASE_STALE",
                "首个修订必须从不可变原始响应开始。",
            )

        revision = {
            "schema_version": _LOCAL_REVISION_SCHEMA,
            **source_identity,
            "base_revision_id": parent_revision_id,
            "base_candidate_sha256": request.base_candidate_sha256,
            "operations": request.operations,
        }
        try:
            result = apply_manual_v2_revision(
                context["source"]["concept"],
                report["original_document"],
                revision,
                approved_paths=request.approved_paths,
                human_confirmed=request.human_confirmed,
                expected_source_identity=source_identity,
                base_document=base_document if parent_revision_id is not None else None,
                base_revision_id=parent_revision_id,
            )
        except LocalIntentRevisionConflict as error:
            self._fail("MECHANISM_INTENT_REVISION_CONFLICT", str(error), 409)

        validation = self._revalidate(context, result["revised_document"])
        payload = {
            "source_identity": source_identity,
            "parent_revision_id": parent_revision_id,
            "revision": revision,
            "operations": result["operations"],
            "changed_paths": result["changed_paths"],
            "candidate": result["revised_document"],
            "candidate_sha256": result["candidate_sha256"],
            "validation": validation,
        }
        metadata = self.revisions.save_revision(
            source_run_id=run_id,
            parent_revision_id=parent_revision_id,
            candidate_sha256=result["candidate_sha256"],
            validation_status=validation["status"],
            source_identity=source_identity,
            payload=payload,
        )
        return self._public_revision(context, metadata, payload, validation)

    def _public_revision(
        self,
        context: Mapping[str, Any],
        metadata: Mapping[str, Any],
        payload: Mapping[str, Any],
        validation: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        if validation is None:
            validation = self._revalidate(context, payload["candidate"])
        return {
            "schema_version": "combat_skillkit_mechanism_intent_revision_v1",
            **{
                key: metadata[key]
                for key in (
                    "revision_id",
                    "source_run_id",
                    "version",
                    "parent_revision_id",
                    "candidate_sha256",
                    "validation_status",
                    "created_at",
                )
            },
            "source_identity": dict(payload["source_identity"]),
            "operations": payload["operations"],
            "changed_paths": payload["changed_paths"],
            "intent": {
                "roles": payload["candidate"].get("roles", {}),
                "effects": payload["candidate"].get("effects", []),
                "states": payload["candidate"].get("states", []),
                "choices": payload["candidate"].get("choices", []),
                "feature_bindings": payload["candidate"].get("feature_bindings", []),
            },
            "validation": validation,
            "b2_handoff_eligible": validation["status"]
            in {"READY_FOR_B2", "READY_FOR_B2_WITH_GAPS"},
            "provider_requests": 0,
        }

    def list_revisions(self, run_id: str) -> dict[str, Any]:
        self.load_run_context(run_id)
        return {
            "source_run_id": run_id,
            "revisions": self.revisions.list_revisions(run_id),
            "handoffs": self.revisions.list_handoffs(run_id),
        }

    def get_revision(self, run_id: str, revision_id: str) -> dict[str, Any]:
        context = self.load_run_context(run_id)
        metadata = self.revisions.load_revision(run_id, revision_id)
        if metadata["source_identity"] != context["diagnosis"]["source_identity"]:
            self._fail("MECHANISM_INTENT_REVISION_SOURCE_STALE", "修订来源 Artifact 已变化。")
        return self._public_revision(
            context,
            metadata,
            metadata["payload"],
        )

    def prepare_handoff(
        self,
        run_id: str,
        request: _MechanismIntentHandoffRequest,
    ) -> dict[str, Any]:
        if request.human_confirmed is not True:
            self._fail("MECHANISM_INTENT_HANDOFF_CONFIRMATION_REQUIRED", "请先明确确认准备 B2 交接产物。", 400)
        context = self.load_run_context(run_id)
        metadata = self.revisions.load_revision(run_id, request.revision_id)
        if metadata["candidate_sha256"] != request.candidate_sha256:
            self._fail("MECHANISM_INTENT_REVISION_BASE_STALE", "确认的修订指纹已经变化。")
        if metadata["source_identity"] != context["diagnosis"]["source_identity"]:
            self._fail("MECHANISM_INTENT_REVISION_SOURCE_STALE", "修订来源 Artifact 已变化。")
        payload = metadata["payload"]
        validation = self._revalidate(context, payload["candidate"])
        if validation["status"] not in {"READY_FOR_B2", "READY_FOR_B2_WITH_GAPS"}:
            self._fail(
                "MECHANISM_INTENT_HANDOFF_BLOCKED",
                "完整 V2 Schema 或 Mapper 仍有待决问题，不能创建 B2 交接候选。",
            )
        mapping = validation["mapping"]
        handoff_id = uuid4().hex
        handoff_payload = {
            "schema_version": "combat_skillkit_b2_handoff_candidate_v1",
            "handoff_id": handoff_id,
            "source_run_id": run_id,
            "source_stage_a_run_id": metadata["source_identity"]["source_stage_a_run_id"],
            "source_revision_id": request.revision_id,
            "source_revision_version": metadata["version"],
            "source_identity": metadata["source_identity"],
            "candidate_sha256": metadata["candidate_sha256"],
            "validation_status": validation["status"],
            "intent": payload["candidate"],
            "dependency_plan": mapping["b1_plan"],
            "runtime_gap_provenance": mapping.get("runtime_gap_provenance", []),
            "handoff_status": "PREPARED_FOR_B2_REVIEW",
            "b2_dispatch_status": "NOT_STARTED",
            "provider_requests": 0,
        }
        handoff = self.revisions.save_handoff(
            handoff_id=handoff_id,
            source_run_id=run_id,
            source_revision_id=request.revision_id,
            candidate_sha256=metadata["candidate_sha256"],
            payload=handoff_payload,
        )
        return {**handoff, "payload": handoff_payload}

    def get_handoff(self, run_id: str, handoff_id: str) -> dict[str, Any]:
        context = self.load_run_context(run_id)
        handoff = self.revisions.load_handoff(run_id, handoff_id)
        payload = handoff["payload"]
        revision = self.revisions.load_revision(run_id, handoff["source_revision_id"])
        if (
            revision["candidate_sha256"] != handoff["candidate_sha256"]
            or payload.get("candidate_sha256") != handoff["candidate_sha256"]
            or revision["source_identity"] != context["diagnosis"]["source_identity"]
        ):
            self._fail("MECHANISM_INTENT_HANDOFF_FINGERPRINT_INVALID", "交接候选指纹不一致。")
        validation = self._revalidate(context, revision["payload"]["candidate"])
        if (
            validation["status"] not in {"READY_FOR_B2", "READY_FOR_B2_WITH_GAPS"}
            or validation["mapping"].get("b1_plan") != payload.get("dependency_plan")
        ):
            self._fail(
                "MECHANISM_INTENT_HANDOFF_REVALIDATION_FAILED",
                "交接候选无法通过当前完整 Schema 和 Mapper 复验。",
            )
        return {key: value for key, value in handoff.items() if key != "payload"} | {
            "payload": payload,
            "validation": validation,
        }


def _add_mechanism_intent_revision_routes(
    router: APIRouter,
    service_factory: Callable[[], _IsolatedMechanismIntentRevisionService],
) -> None:
    @router.get("/{run_id}/mechanism-intent-v2/diagnosis")
    def read_v2_intent_diagnosis(run_id: str):
        return service_factory().public_diagnosis(run_id)

    @router.get("/{run_id}/mechanism-intent-v2/revisions")
    def list_v2_intent_revisions(run_id: str):
        return service_factory().list_revisions(run_id)

    @router.post("/{run_id}/mechanism-intent-v2/revisions", status_code=201)
    def save_v2_intent_revision(run_id: str, payload: _MechanismIntentRevisionRequest):
        return service_factory().create_revision(run_id, payload)

    @router.get("/{run_id}/mechanism-intent-v2/revisions/{revision_id}")
    def read_v2_intent_revision(run_id: str, revision_id: str):
        return service_factory().get_revision(run_id, revision_id)

    @router.post("/{run_id}/mechanism-intent-v2/handoffs", status_code=201)
    def prepare_v2_b2_handoff(run_id: str, payload: _MechanismIntentHandoffRequest):
        return service_factory().prepare_handoff(run_id, payload)

    @router.get("/{run_id}/mechanism-intent-v2/handoffs/{handoff_id}")
    def read_v2_b2_handoff(run_id: str, handoff_id: str):
        return service_factory().get_handoff(run_id, handoff_id)


def create_isolated_v2_intent_revision_app(
    scratch: Path,
    *,
    stage_a_snapshot: Path,
    artifact_store: StageResponseArtifactStore | None = None,
    revision_protector: Any | None = None,
    allowed_origins: tuple[str, ...] = ("http://127.0.0.1:3000", "http://localhost:3000"),
) -> FastAPI:
    """Serve only read/revision/handoff operations for an existing isolated Run."""
    scratch = scratch.resolve(strict=True)
    protector = revision_protector or WindowsDPAPISecretProtector()
    store = artifact_store or StageResponseArtifactStore(
        scratch / "artifacts", WindowsDPAPISecretProtector()
    )
    service = _IsolatedMechanismIntentRevisionService(
        scratch,
        stage_a_snapshot,
        store,
        protector,
    )

    app = FastAPI(title="Isolated V6 Mechanism Intent Review", docs_url=None, redoc_url=None)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(allowed_origins),
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
        allow_credentials=False,
    )
    @app.get("/healthz")
    def revision_service_health():
        return {
            "service": "isolated-v6-b1-intent-revision",
            "status": "READY",
            "provider_calls_enabled": False,
        }

    router = APIRouter(
        prefix=RUNS_PATH,
        dependencies=[Depends(require_loopback_request)],
    )

    @app.exception_handler(WebApplicationError)
    async def application_error(_request: Request, error: WebApplicationError):
        return JSONResponse(
            status_code=error.status_code,
            content=to_error_response(error).model_dump(mode="json"),
        )

    _add_mechanism_intent_revision_routes(router, lambda: service)
    app.include_router(router)
    app.state.mechanism_intent_revision_service = service
    app.state.provider_calls_enabled = False
    return app


def create_isolated_app(
    scratch: Path,
    *,
    fake_provider,
    world_adapter,
    numeric: CombatSkillKitNumericIRV2 | None = None,
    scenario: dict | None = None,
    artifact_store=None,
    stage_a_snapshot: Path | None = None,
    allow_live_provider_experiments: bool = False,
    live_provider_resolver: Callable[[str], Any] | None = None,
    revision_protector: Any | None = None,
) -> FastAPI:
    """Expose fake decomposition and opt-in, one-request B1 experiment routes."""
    scratch = scratch.resolve(strict=True)
    temp_root = Path(gettempdir()).resolve()
    if scratch == temp_root or not scratch.is_relative_to(temp_root):
        raise ValueError("The experiment requires a dedicated temporary directory.")
    if any(
        os.environ.get(key)
        for key in (
            "GAME_AI_AGENT_DB_WATERMARK_PATH",
            "GAME_AI_AGENT_DB_FILE_IDENTITY",
            "GAME_AI_AGENT_DB_BACKUP_DIRECTORY",
        )
    ):
        raise ValueError("Managed Studio database settings must be absent in the offline process.")
    database = scratch / "isolated-stage-b.sqlite3"
    if database.exists() or database.is_symlink():
        raise ValueError("The experiment requires a new scratch database.")
    if artifact_store is not None and not artifact_store.root.resolve().is_relative_to(scratch):
        raise ValueError("The experiment requires a scratch artifact store.")
    if allow_live_provider_experiments is True and (
        stage_a_snapshot is None
        or live_provider_resolver is None
        or artifact_store is None
    ):
        raise ValueError(
            "Live B1 experiments require a read-only Stage A backup, provider resolver, and scratch artifact store."
        )
    service = _DecompositionService(
        database,
        fake_provider,
        world_adapter,
        numeric,
        scenario,
        artifact_store,
        stage_a_snapshot=stage_a_snapshot,
        allow_live_provider_experiments=allow_live_provider_experiments,
        live_provider_resolver=live_provider_resolver,
    )

    @asynccontextmanager
    async def lifespan(_app):
        try:
            yield
        finally:
            service.shutdown()

    app = FastAPI(lifespan=lifespan)
    app.state.combat_designer = service
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://127.0.0.1:3000", "http://localhost:3000"],
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
        allow_credentials=False,
    )
    router = APIRouter(prefix=RUNS_PATH, dependencies=[Depends(require_loopback_request)])
    experiment_router = APIRouter(
        prefix=B1_EXPERIMENT_PATH,
        dependencies=[Depends(require_loopback_request)],
    )
    if stage_a_snapshot is not None and artifact_store is not None:
        review_service_holder: dict[str, _IsolatedMechanismIntentRevisionService] = {}

        def get_review_service() -> _IsolatedMechanismIntentRevisionService:
            if not database.is_file():
                raise WebApplicationError(
                    "DECOMPOSITION_RUN_NOT_FOUND",
                    "当前隔离应用还没有已保存的 B1 Run。",
                    status_code=404,
                    stage=_MECHANIC_STAGE,
                    retryable=False,
                )
            review_service = review_service_holder.get("service")
            if review_service is None:
                review_service = _IsolatedMechanismIntentRevisionService(
                    scratch,
                    stage_a_snapshot,
                    artifact_store,
                    revision_protector
                    or getattr(artifact_store, "_protector", None)
                    or WindowsDPAPISecretProtector(),
                )
                review_service_holder["service"] = review_service
            return review_service

        _add_mechanism_intent_revision_routes(router, get_review_service)
        app.state.mechanism_intent_revision_service_factory = get_review_service

    @app.exception_handler(WebApplicationError)
    async def application_error(_request: Request, error: WebApplicationError):
        return JSONResponse(
            status_code=error.status_code, content=to_error_response(error).model_dump(mode="json")
        )

    @router.post("", status_code=202)
    def start(payload: dict):
        if not payload.get("reuse_core_from_run_id") or any(
            key in payload
            for key in (
                "stop_after_stage",
                "stage_b_model_experiment",
                "b1_output_mode",
                "comparison_run_id",
            )
        ):
            raise _request_error("The isolated endpoint requires explicit saved V6 Stage A reuse.")
        return service.start_ai_generation(payload)

    @router.get("/{run_id}")
    def read(run_id: str):
        return service._public_run(run_id)

    @router.post("/{run_id}/cancel")
    def cancel(run_id: str):
        service._public_run(run_id)
        return service.cancel_ai_generation_run(run_id)

    @experiment_router.post("", status_code=202)
    def start_b1(payload: _B1ExperimentRequest):
        return service.start_b1_experiment(payload)

    app.include_router(router)
    app.include_router(experiment_router)
    return app


def main(argv: list[str] | None = None) -> int:
    """Launch the review-only server for a previously saved isolated B1 Run."""
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    revision = commands.add_parser(
        "revision-server",
        help="serve only read, human revision and handoff preparation for isolated B1 Runs",
    )
    revision.add_argument("--scratch-root", type=Path, required=True)
    revision.add_argument("--stage-a-snapshot", type=Path, required=True)
    revision.add_argument("--host", choices=("127.0.0.1", "localhost"), default="127.0.0.1")
    revision.add_argument("--port", type=int, default=8100)
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535")
    try:
        scratch = args.scratch_root.resolve(strict=True)
        snapshot = args.stage_a_snapshot.resolve(strict=True)
        artifact_store = StageResponseArtifactStore(
            scratch / "artifacts",
            WindowsDPAPISecretProtector(),
        )
        app = create_isolated_v2_intent_revision_app(
            scratch,
            stage_a_snapshot=snapshot,
            artifact_store=artifact_store,
            revision_protector=WindowsDPAPISecretProtector(),
        )
    except (OSError, ValueError, StageResponseArtifactError) as error:
        parser.exit(2, f"Revision server setup failed ({type(error).__name__}): {error}\n")
    import uvicorn

    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
