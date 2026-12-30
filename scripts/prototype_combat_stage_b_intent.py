"""Offline Stage B experiment: can design intent be lowered without guessing?

The input describes player actions and their consequences. Only this prototype
allocates events, ties them to Runtime admission rules, and hands a complete
plan to the existing isolated B1 validator. Partial mappings are for review.
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import json
import re
import sqlite3
from collections import defaultdict
from contextlib import closing
from pathlib import Path
from typing import Any, Mapping

from jsonschema import Draft202012Validator
from pydantic import ValidationError

from scripts.stage_b_decomposition_api import (
    _ACTIVATION_FIELDS_BY_COST,
    _B1_SCHEMA_VERSION,
    _ECHO_FOLDBACK_GAP,
    _ECHO_SPLIT_GAP,
    _ECHO_WAIT_GAP,
    _Q_AXIS_TIMING_FIELDS,
    _b1_schema,
    _lightweight_stage_b_plan,
    _plan_event_rules,
    _stage_a_intent_bindings,
    _uses_echo_reference_contract,
    read_stage_a_reference,
)

# isort: split
from character_intelligence.combat_skillkit_creative_ir import (
    ALL_SKILL_SLOTS,
    OPTIONAL_R_EVENT_LOWERING,
    SKILL_TIMING_INTENT_TO_MACHINE_EVENT,
    CombatSkillKitConceptIRV2,
)
from character_intelligence.combat_skillkit_mechanism_intent import (
    COMBAT_SKILLKIT_MECHANISM_INTENT_V1,
    CombatSkillKitMechanismIntentV1,
    CombatSkillKitMechanismIntentV2,
    _Choice,
    _ChoiceV2,
    _Effect,
    _EffectV2,
    _Feature,
    _FeatureBindingV2,
    _Roles,
    _State,
    _StateV2,
    _Step,
)
from web.services.combat_designer import _content_sha256
from web.services.llm_provider_settings import WindowsDPAPISecretProtector
from web.services.stage_response_artifacts import (
    StageResponseArtifactError,
    StageResponseArtifactStore,
)

MechanismIntent = CombatSkillKitMechanismIntentV1
_KINDS = {
    "gain": "resource_gain",
    "spend": "resource_spend",
    "open": "state_apply",
    "consume": "state_consume",
    "clear": "state_clear",
    "strike": "damage",
    "react": "reactive_damage",
    "assist": "team_followup",
    "observe": "trigger",
}
# A vocabulary translation, not a second legality table. The existing table
# decides if a translated moment can drive this operation in this slot/mode.
_TIMING = {
    "cast": "activation",
    "own_impact": "direct_hit",
    "ally_impact": "next_actor_direct_hit",
    "switch_in": "support_entry",
    "target_lost": "target_invalidated",
    "state_spent": "state_consumed",
    "first_beat": "first_axis_beat",
    "second_beat": "second_axis_beat",
}
_SPATIAL_GAPS = {
    "projectile_turn": "No Runtime callback for a projectile reaching its turn point.",
    "echo_opens": "No Runtime callback for an echo formed by a turning projectile.",
    "crosses_echo": "No Runtime event linking a moving projectile to crossing an echo.",
    "split_impact": "No separate projectile instances, impacts and per-child echo placement.",
    "cluster_ready": "No verified trigger for enemies clustering in the required area.",
    "projectile_tracks": "No Runtime consumer for additional split projectile tracking.",
    "ally_impact": "A teammate hit does not automatically execute a Support switch or follow-up.",
}
_GAP_CAPABILITIES = {
    "projectile_turn": "delayed_foldback",
    "echo_opens": "delayed_foldback",
    "crosses_echo": "projectile_crossing",
    "split_impact": "independent_split_projectiles",
    "cluster_ready": "cluster_detection",
    "projectile_tracks": "projectile_tracking",
    "ally_impact": "automatic_support_followup",
}
_STATE_KINDS = {
    "open": "creator",
    "consume": "consumer",
    "clear": "consumer",
    "strike": "reader",
    "react": "reactive",
}
_KNOWN_RUNS = {
    "first": "c9d11d38f3614feaadb125565f7cf9db",
    "second": "0b2792b5b7974df3a6cedb473d380d6a",
}


def _issue(questions, field, code, detail, *, category="NEEDS_DECISION"):
    questions.append({"field": field, "code": code, "detail": detail, "category": category})


def _resource_candidates(slot, effect, resources):
    permission = "gained_by_slots" if effect == "gain" else "spent_by_slots"
    return [
        resource_id
        for resource_id, resource in resources.items()
        if slot in getattr(resource, permission)
    ]


def _resolved_on(step, resources):
    if step.effect not in {"gain", "spend"} or step.on is not None:
        return step.on
    candidates = _resource_candidates(step.slot, step.effect, resources)
    return candidates[0] if len(candidates) == 1 else None


def _selector(step, resources=None):
    reference = _resolved_on(step, resources or {})
    return step.slot, step.effect, reference, step.when, step.mode


def _stable_event_id(effect, *, resolved_on=None):
    semantic = effect.model_dump(include={"slot", "effect", "on", "when", "mode", "recipient"})
    semantic["on"] = effect.on if resolved_on is None else resolved_on
    return f"evt_{effect.slot}_{_content_sha256(semantic)[:16]}"


def _role_rows(intent):
    rows = {}
    for slot in ALL_SKILL_SLOTS:
        role = getattr(intent.roles, slot)
        rows[slot] = {
            "status": "DEFINED" if role else "NO_SKILL",
            "role_in_loop": role.role_in_loop if role else None,
            "duty": role.duty if role else "",
            "input_type": (
                {"support": "support_switch", "passive": "passive_trigger"}.get(
                    slot, "direct_action"
                )
                if role
                else None
            ),
            "activation_cost_mode": role.cost if role else None,
            "activation_numeric_fields": list(_ACTIVATION_FIELDS_BY_COST[role.cost])
            if role
            else [],
            "constraints": role.constraints if role else [],
            "mode_constraints": [
                {
                    **mode.model_dump(),
                    "required_numeric_fields": list(
                        dict.fromkeys(
                            field
                            for effect in intent.effects
                            if effect.slot == slot and effect.mode == mode.name
                            for field in _Q_AXIS_TIMING_FIELDS.get(_TIMING.get(effect.when), ())
                        )
                    ),
                }
                for mode in role.modes
            ]
            if role
            else [],
        }
    return rows


def _allowed_event(event, rules):
    return any(
        event["kind"] in rule["kind"]
        and event["slot"] in rule["slots"]
        and event["timing_intent"] == rule["timing_intent"]
        and (rule["mode"] != "required" or event.get("mode_name"))
        and (rule["mode"] != "main" or not event.get("mode_name"))
        and (
            not rule["state_operations"] or event.get("state_operation") in rule["state_operations"]
        )
        for rule in rules
    )


def _named_echo_gap(effect, moment):
    if effect.slot == "e" and effect.effect == "open" and moment == "projectile_turn":
        return _ECHO_FOLDBACK_GAP
    if effect.effect == "strike" and moment == "split_impact":
        return _ECHO_SPLIT_GAP
    if effect.effect == "observe" and moment == "cluster_ready":
        return _ECHO_WAIT_GAP
    return None


def _lower_effect(
    effect,
    index,
    resources,
    states,
    roles,
    rules,
    echo,
    questions,
    binding_provenance,
    *,
    gap_id_override=None,
    binding_source_override=None,
):
    field = f"effects[{index}]"
    meaning = effect.effect
    moment = effect.when
    reference = None
    if meaning in {"gain", "spend"}:
        resource_id = effect.on
        candidates = _resource_candidates(effect.slot, meaning, resources)
        binding_source = binding_source_override or "model_reference"
        if resource_id is None:
            if len(candidates) == 1:
                resource_id = candidates[0]
                binding_source = "unique_stage_a_permission"
            elif len(candidates) > 1:
                _issue(
                    questions,
                    f"{field}.on",
                    "RESOURCE_REFERENCE_AMBIGUOUS",
                    {"slot": effect.slot, "effect": meaning, "candidates": candidates},
                )
                return None, None
        resource = resources.get(resource_id)
        allowed = (
            (resource.gained_by_slots if meaning == "gain" else resource.spent_by_slots)
            if resource
            else ()
        )
        if effect.slot not in allowed:
            _issue(
                questions,
                f"{field}.on",
                "RESOURCE_OWNER_CONFLICT",
                {
                    "resource": resource_id,
                    "proposed_slot": effect.slot,
                    "stage_a_slots": list(allowed),
                },
                category="DESIGN_CONFLICT",
            )
            return None, None
        reference = {"namespace": "resource", "id": resource_id}
        binding_provenance.append(
            {
                "field_path": f"{field}.on",
                "namespace": "resource",
                "reference_id": resource_id,
                "source": binding_source,
                "authorized_slots": list(allowed),
            }
        )
    if meaning in {"open", "consume", "clear", "react"} or (meaning == "strike" and effect.on):
        if effect.on not in states:
            if effect.on in resources:
                _issue(
                    questions,
                    f"{field}.on",
                    "REFERENCE_NAMESPACE_MISMATCH",
                    {
                        "reference_id": effect.on,
                        "actual_namespace": "resource",
                        "required_namespace": "state",
                        "state_action": meaning,
                    },
                )
                return None, None
            _issue(questions, f"{field}.on", "STATE_REQUIRED", effect.text)
            return None, None
        reference = {"namespace": "state", "id": effect.on}

    possibilities = set(effect.alternate_moments)
    if moment is not None:
        possibilities.add(moment)
    if len(possibilities) != 1 or moment is None:
        _issue(
            questions,
            f"{field}.when",
            "MOMENT_UNRESOLVED",
            {
                "intent": effect.text,
                "possibilities": sorted(possibilities),
            },
        )
        return None, None
    if roles.get(effect.slot, {}).get("status") != "DEFINED":
        _issue(
            questions, f"{field}.slot", "SKILL_NOT_DEFINED", effect.slot, category="DESIGN_CONFLICT"
        )
        return None, None

    if effect.gap and moment not in _SPATIAL_GAPS:
        _issue(
            questions,
            f"{field}.gap",
            "GAP_CLAIM_REQUIRES_UNMAPPED_SEMANTIC_MOMENT",
            {"moment": moment, "claim": effect.gap},
        )
        return None, None
    timing = _TIMING.get(moment)
    gap_reason = effect.gap or _SPATIAL_GAPS.get(moment)
    if gap_reason and (not effect.text.strip() or (effect.gap and not effect.gap.strip())):
        _issue(
            questions,
            field,
            "GAP_DESIGN_INTENT_UNRESOLVED",
            {"moment": moment, "effect": meaning},
        )
        return None, None
    event = {
        "event_id": _stable_event_id(effect, resolved_on=resource_id if meaning in {"gain", "spend"} else None),
        "slot": effect.slot,
        "kind": _KINDS[meaning],
        "timing_intent": timing,
        "trigger_text": effect.text,
        "target": effect.recipient,
    }
    if reference:
        event["reference"] = reference
    if meaning == "open":
        event["state_operation"] = (
            "create_if_marked_target_exists"
            if effect.marked_target
            else "create_after_direct_hit"
            if moment == "own_impact"
            else "create"
        )
    elif meaning == "consume":
        event["state_operation"] = "consume_on_direct_hit"
    elif meaning == "clear":
        event["state_operation"] = "clear"
    if effect.mode:
        assigned = roles[effect.slot]["mode_constraints"]
        mode = next((item for item in assigned if item["name"] == effect.mode), None)
        if mode is None:
            _issue(questions, f"{field}.mode", "MODE_NOT_DECLARED", effect.mode)
            return None, None
        event.update(
            mode_name=mode["name"],
            mode_condition=mode["condition"],
            mode_numeric_fields=mode["required_numeric_fields"],
        )
    if gap_reason and meaning != "react":
        # The pre-check only permits claims attached to an unimplemented
        # semantic moment, so ordinary Runtime combinations cannot be hidden as GAPs.
        gap_id = gap_id_override or (_named_echo_gap(effect, moment) if echo else None)
        gap_id = gap_id or f"gap_{event['event_id']}"
        event.update(timing_intent=None, runtime_gap_id=gap_id)
        return event, {
            "gap_id": gap_id,
            "event_id": event["event_id"],
            "design_intent": effect.text,
            "missing_capability": gap_reason,
        }
    if meaning == "react":
        if moment == "own_impact" and effect.reacting_to and not effect.mode and not gap_reason:
            event["source_skill_slots"] = effect.reacting_to
            return event, None
        _issue(questions, field, "REACTION_PREREQUISITES_UNRESOLVED", effect.text)
        return None, None
    if not _allowed_event(event, rules):
        _issue(
            questions,
            f"{field}.when",
            "NO_RUNTIME_MAPPING_FOR_DECLARED_MOMENT",
            {
                "intent": effect.text,
                "moment": moment,
                "slot": effect.slot,
            },
            category="DESIGN_CONFLICT",
        )
        return None, None
    return event, None


def _underlying_state_trigger(event):
    # A later actor's hit and a bonus from consuming on hit share the hit boundary.
    timing = event["timing_intent"]
    return "direct_hit" if timing in {"next_actor_direct_hit", "state_consumed"} else timing


def _event_bound_order_issue(creator, use, path, expiry):
    """Check a declared path against the Runtime's pre-action expiry phase."""
    if creator not in path or creator["timing_intent"] is None:
        return "STATE_EXPIRY_ORDER_UNRESOLVED"
    creation = path.index(creator)
    expiry_positions = [
        index for index, event in enumerate(path) if _underlying_state_trigger(event) == expiry
    ]
    # Expiry at creation itself only clears an older instance of the State.
    boundary = next((index for index in expiry_positions if index > creation), None)
    if boundary is None:
        if any(index < creation for index in expiry_positions):
            return "STATE_EXPIRY_BEFORE_CREATION"
        return "STATE_EXPIRY_ORDER_UNRESOLVED"
    if creator["target"] != "self" and path[boundary]["target"] != creator["target"]:
        return "STATE_EXPIRY_ORDER_UNRESOLVED"
    if use is not None and path.index(use) >= boundary:
        return "STATE_USED_AFTER_EXPIRY"
    if use is None:
        return None
    if use["timing_intent"] is None:
        return "STATE_EXPIRY_ORDER_UNRESOLVED"
    if expiry == "activation" and _underlying_state_trigger(use) == "direct_hit":
        # A hit necessarily follows its source activation, even if the model
        # omitted that activation from the path. It could expire this State.
        if use["timing_intent"] == "next_actor_direct_hit":
            return "STATE_EXPIRY_ORDER_UNRESOLVED"
        source_slots = use.get("source_skill_slots", [use["slot"]])
        launched = {
            event["slot"]
            for event in path[: creation + 1]
            if event["timing_intent"] == "activation"
            and event.get("mode_name") in (None, use.get("mode_name"))
        }
        if not set(source_slots).issubset(launched):
            return "STATE_EXPIRY_ORDER_UNRESOLVED"
    return None


def _state_rows(states, events, choice_rows, questions, edges):
    by_id = {event["event_id"]: event for _, event in events}
    choice_paths = [[by_id[event_id] for event_id in row["event_path"]] for row in choice_rows]
    rows = []
    for state in states.values():
        field = f"states.{state.state_id}"
        expiry = _TIMING.get(state.ends_when)
        if state.lifetime == "event_bound":
            if SKILL_TIMING_INTENT_TO_MACHINE_EVENT.get(expiry) not in OPTIONAL_R_EVENT_LOWERING:
                _issue(questions, field, "STATE_EXPIRY_UNRESOLVED", state.model_dump())
                expiry = None
        elif state.ends_when is not None:
            _issue(questions, field, "STATE_EXPIRY_UNRESOLVED", state.model_dump())
            expiry = None
        groups = {role: [] for role in _STATE_KINDS.values()}
        for effect, event in events:
            reference = event.get("reference", {})
            if reference.get("namespace") == "state" and reference.get("id") == state.state_id:
                groups[_STATE_KINDS[effect.effect]].append(event)
        creators = groups["creator"]
        uses = [*groups["reader"], *groups["consumer"], *groups["reactive"]]
        if len(creators) != 1:
            _issue(questions, field, "STATE_CREATOR_NOT_UNIQUE", len(creators))
        else:
            creator = creators[0]
            for use in uses or [None]:
                subject = use if use is not None else creator
                paths = [path for path in choice_paths if subject in path]
                errors = set()
                if use is not None and expiry and _underlying_state_trigger(use) == expiry:
                    errors.add("USE_AT_EXPIRY_UNRESOLVED")
                elif use is not None and (
                    use["timing_intent"] != "next_actor_direct_hit"
                    and creator["slot"] in use.get("source_skill_slots", [use["slot"]])
                    and creator["timing_intent"] is not None
                    and creator["timing_intent"] == _underlying_state_trigger(use)
                ):
                    errors.add("SAME_TRIGGER_STATE_ORDER_UNRESOLVED")
                elif use is not None and any(
                    creator in path and path.index(use) < path.index(creator) for path in paths
                ):
                    errors.add("STATE_USED_BEFORE_CREATION")
                elif expiry:
                    errors.update(
                        _event_bound_order_issue(creator, use, path, expiry)
                        for path in paths or [[]]
                    )
                    errors.discard(None)
                elif use is not None and state.lifetime != "event_bound":
                    # The named State is a prerequisite. This dependency is
                    # not used as evidence of an event-bound expiry order.
                    edges.add((creator["event_id"], use["event_id"]))
                for code in sorted(errors):
                    _issue(
                        questions,
                        field,
                        code,
                        {
                            "creator": creator["event_id"],
                            "use": subject["event_id"],
                            "expiry": expiry,
                        },
                        category=(
                            "NEEDS_DECISION"
                            if code.endswith("_UNRESOLVED") and code != "USE_AT_EXPIRY_UNRESOLVED"
                            else "DESIGN_CONFLICT"
                        ),
                    )
        rows.append(
            {
                "state_id": state.state_id,
                "name": state.name,
                "purpose": state.purpose,
                "lifecycle": state.lifetime,
                "expires_on_intent": expiry,
                **{
                    f"{role}_event_ids": [event["event_id"] for event in group]
                    for role, group in groups.items()
                },
            }
        )
    return rows


def _axis_edges(events, questions, edges):
    for effect, reward in events:
        if reward["timing_intent"] not in _Q_AXIS_TIMING_FIELDS:
            continue
        starts = [
            start
            for gate, start in events
            if gate.slot == "q"
            and gate.effect == "open"
            and gate.marked_target
            and gate.mode in (None, effect.mode)
            and start["timing_intent"] == "activation"
        ]
        if len(starts) != 1:
            _issue(questions, "roles.q", "Q_AXIS_LAUNCH_UNRESOLVED", reward["event_id"])
        else:
            edges.add((starts[0]["event_id"], reward["event_id"]))
        if effect.when != "second_beat":
            continue
        first_beats = [
            event
            for first, event in events
            if first.slot == "q"
            and first.mode == effect.mode
            and event["timing_intent"] == "first_axis_beat"
        ]
        if len(first_beats) != 1:
            _issue(questions, "roles.q", "Q_FIRST_BEAT_UNRESOLVED", reward["event_id"])
        else:
            edges.add((first_beats[0]["event_id"], reward["event_id"]))


def _choice_rows(concept, choices, mapped, states, resources, questions, edges):
    rows = []
    frozen = concept.player_decision.alternatives if concept.player_decision else []
    names = {item.action for item in frozen}
    actual = [choice.action for choice in choices]
    if set(actual) != names or len(actual) != len(names):
        _issue(
            questions, "choices", "STAGE_A_CHOICES_UNALIGNED", actual, category="DESIGN_CONFLICT"
        )
    for index, choice in enumerate(choices):
        field = f"choices[{index}]"
        if not choice.steps or not choice.risk:
            _issue(questions, field, "CHOICE_PATH_OR_RISK_UNSTATED", choice.action)
        invalid = [
            step.model_dump()
            for step in choice.steps
            if len(mapped.get(_selector(step, resources), [])) != 1
        ]
        if invalid:
            _issue(questions, f"{field}.steps", "CHOICE_STEP_UNRESOLVED", invalid)
        if choice.window and states.get(choice.window, None) is None:
            _issue(questions, f"{field}.window", "CHOICE_WINDOW_UNDECLARED", choice.window)
        if invalid or not choice.steps:
            continue
        closed_states = set()
        for step_index, step in enumerate(choice.steps):
            if step.on not in states or step.effect not in _STATE_KINDS:
                continue
            relation = _STATE_KINDS[step.effect]
            if relation == "creator":
                closed_states.discard(step.on)
                continue
            if step.on in closed_states:
                _issue(
                    questions,
                    f"{field}.steps[{step_index}]",
                    "STATE_ALREADY_CONSUMED_ON_PATH",
                    step.on,
                    category="DESIGN_CONFLICT",
                )
            if relation == "consumer":
                closed_states.add(step.on)
        ids = [mapped[_selector(step, resources)][0]["event_id"] for step in choice.steps]
        if len(ids) != len(set(ids)):
            _issue(
                questions, f"{field}.steps", "CHOICE_REPEATS_UNDISTINGUISHED_STEP", choice.action
            )
            continue
        edges.update(zip(ids, ids[1:]))
        rows.append(
            {
                "choice_action": choice.action,
                "operational_path": choice.condition,
                "expected_battle_benefit": choice.benefit,
                "window_state_id": choice.window,
                "skill_slots": list(dict.fromkeys(step.slot for step in choice.steps)),
                "event_path": ids,
            }
        )
    return rows


def _echo_choices(concept, intent, questions):
    if not _uses_echo_reference_contract(concept):
        return
    opening = [
        e
        for e in intent.effects
        if e.slot == "e" and e.effect == "open" and e.when == "projectile_turn"
    ]
    window = opening[0].on if len(opening) == 1 else None
    if window is None or not any(
        s.state_id == window and s.lifetime == "timed" for s in intent.states
    ):
        _issue(
            questions,
            "states",
            "ECHO_NEEDS_SHORT_FOLDBACK_WINDOW",
            window,
            category="DESIGN_CONFLICT",
        )
    immediate_action, waiting_action = (
        item.action for item in concept.player_decision.alternatives
    )
    for index, choice in enumerate(intent.choices):
        if choice.action not in {immediate_action, waiting_action} or not choice.steps:
            continue
        if window != choice.window:
            _issue(
                questions,
                f"choices[{index}].window",
                "CHOICE_USES_DIFFERENT_WINDOW",
                {"expected": window, "actual": choice.window},
                category="DESIGN_CONFLICT",
            )
        opens = gains = consumes = spends = None
        for step_index, step in enumerate(choice.steps):
            if step.slot != "e":
                continue
            if step.effect == "open" and step.on == window and step.when == "projectile_turn":
                opens = step_index
            if step.effect == "gain" and step.on == "echo_count":
                gains = step_index
            if step.effect == "consume" and step.on == window and step.when == "crosses_echo":
                consumes = step_index
            if step.effect == "spend" and step.on == "echo_count" and step.when == "crosses_echo":
                spends = step_index
        final = choice.steps[-1]
        causal_chain = (opens, gains, consumes, spends)
        if (
            None in causal_chain
            or opens >= gains
            or gains >= min(consumes, spends)
            or max(consumes, spends) >= len(choice.steps) - 1
            or (final.effect, final.when) != ("strike", "split_impact")
        ):
            _issue(
                questions, f"choices[{index}].steps", "ECHO_CAUSAL_CHAIN_INCOMPLETE", choice.action
            )
        waits = [
            i for i, step in enumerate(choice.steps) if step.when in {"switch_in", "cluster_ready"}
        ]
        if choice.action == immediate_action:
            if waits:
                _issue(questions, f"choices[{index}].steps", "IMMEDIATE_PATH_INCLUDES_WAIT", waits)
            continue
        if (
            opens is None
            or not waits
            or min(waits) < opens
            or (consumes is not None and max(waits) >= consumes)
        ):
            _issue(
                questions,
                f"choices[{index}].steps",
                "WAIT_NOT_INSIDE_ECHO_WINDOW",
                {"opens": opens, "waits": waits},
                category="DESIGN_CONFLICT",
            )
        if choice.risk is None or choice.risk.kind != "window_expires":
            _issue(questions, f"choices[{index}].risk", "ECHO_EXPIRY_RISK_UNSTATED", window)


def _map_v1_intent(
    concept: CombatSkillKitConceptIRV2,
    intent: MechanismIntent,
    *,
    extra_questions=(),
    gap_id_overrides=None,
    gap_sources=None,
    binding_source_overrides=None,
) -> dict:
    """Return a validated existing B1 plan or a reviewable partial mapping."""
    questions = list(extra_questions)
    edges = set()
    roles = _role_rows(intent)
    resources = {item.resource_id: item for item in concept.resources}
    states = {item.state_id: item for item in intent.states}
    if len(states) != len(intent.states):
        _issue(questions, "states", "STATE_ID_CONFLICT", sorted(states))
    rules = _plan_event_rules(concept)
    mapped = defaultdict(list)
    pairs = []
    gaps = []
    gap_provenance = []
    binding_provenance = []
    gap_id_overrides = gap_id_overrides or {}
    gap_sources = gap_sources or {}
    binding_source_overrides = binding_source_overrides or {}
    ids = set()
    gap_ids = set()
    echo = _uses_echo_reference_contract(concept)
    for index, effect in enumerate(intent.effects):
        event, gap = _lower_effect(
            effect,
            index,
            resources,
            states,
            roles,
            rules,
            echo,
            questions,
            binding_provenance,
            gap_id_override=gap_id_overrides.get(index),
            binding_source_override=binding_source_overrides.get(index),
        )
        if event is None:
            continue
        if event["event_id"] in ids:
            _issue(questions, f"effects[{index}]", "SEMANTIC_EVENT_NOT_UNIQUE", effect.text)
            continue
        if gap and gap["gap_id"] in gap_ids:
            # One Runtime limitation can block several distinct semantic effects.
            # Keep each effect and give its diagnostic GAP row a stable local ID.
            suffix = event["event_id"].rsplit("_", 1)[-1][:8]
            gap["gap_id"] = f"{gap['gap_id']}_{suffix}"
            event["runtime_gap_id"] = gap["gap_id"]
        ids.add(event["event_id"])
        pairs.append((effect, event))
        mapped[_selector(effect, resources)].append(event)
        if gap:
            gap_ids.add(gap["gap_id"])
            gaps.append(gap)
            source = gap_sources.get(index)
            gap_provenance.append(
                {
                    "gap_id": gap["gap_id"],
                    "event_id": event["event_id"],
                    "source": (
                        source["source"]
                        if isinstance(source, dict)
                        else "model_declared"
                        if effect.gap
                        else "runtime_moment"
                    ),
                    **(
                        {"source_ref": source["source_ref"]}
                        if isinstance(source, dict) and source.get("source_ref")
                        else {}
                    ),
                    "effect_path": f"effects[{index}]",
                    "moment": effect.when,
                    "capability": _GAP_CAPABILITIES[effect.when],
                    "runtime_basis": _SPATIAL_GAPS[effect.when],
                }
            )

    _axis_edges(pairs, questions, edges)
    choice_rows = _choice_rows(
        concept, intent.choices, mapped, states, resources, questions, edges
    )
    state_rows = _state_rows(states, pairs, choice_rows, questions, edges)
    _echo_choices(concept, intent, questions)
    support_pairs = [(effect, event) for effect, event in pairs if effect.slot == "support"]
    entry_ids = {
        event["event_id"] for _, event in support_pairs if event["timing_intent"] == "support_entry"
    }
    support_relations = [
        {
            "event_id": event["event_id"],
            "related_skill_slot": effect.collaboration,
            "coordination": effect.text,
            "expected_benefit": effect.benefit,
        }
        for effect, event in support_pairs
        if effect.collaboration not in (None, "support")
        and roles[effect.collaboration]["status"] == "DEFINED"
        and effect.benefit
        and effect.benefit.strip()
        and effect.text.strip()
    ]
    if not entry_ids:
        _issue(
            questions,
            "roles.support",
            "SUPPORT_SWITCH_EFFECT_UNRESOLVED",
            "需要合法支援切入及相应效果。",
        )
    elif not any(relation["event_id"] in entry_ids for relation in support_relations):
        _issue(
            questions,
            "effects",
            "SUPPORT_COORDINATION_UNRESOLVED",
            {"entry_event_ids": sorted(entry_ids), "required_fields": ["collaboration", "benefit"]},
        )
    events = [event for _, event in pairs]
    document = {
        "schema_version": _B1_SCHEMA_VERSION,
        "skill_roles": roles,
        "events": events,
        "resource_paths": [
            {
                "resource_id": resource_id,
                "producer_event_ids": [
                    event["event_id"]
                    for effect, event in pairs
                    if event.get("reference") == {"namespace": "resource", "id": resource_id}
                    and effect.effect == "gain"
                ],
                "consumer_event_ids": [
                    event["event_id"]
                    for effect, event in pairs
                    if event.get("reference") == {"namespace": "resource", "id": resource_id}
                    and effect.effect == "spend"
                ],
            }
            for resource_id in resources
        ],
        "states": state_rows,
        "event_order": [
            {"before_event_id": before, "after_event_id": after} for before, after in sorted(edges)
        ],
        "support_relations": support_relations,
        "runtime_gaps": gaps,
        "decision_branches": choice_rows,
        "feature_constraints": [
            {
                "feature_id": feature.feature,
                "skill_slots": feature.slots,
                "preservation_rule": feature.promise,
            }
            for feature in intent.features
        ],
    }
    if set(concept.core_mechanic.mechanic_features) != {item.feature for item in intent.features}:
        _issue(
            questions,
            "features",
            "STAGE_A_FEATURES_UNALIGNED",
            [item.feature for item in intent.features],
            category="DESIGN_CONFLICT",
        )
    for path in document["resource_paths"]:
        resource = resources[path["resource_id"]]
        if resource.gained_by_slots and not path["producer_event_ids"]:
            _issue(
                questions,
                f"resources.{resource.resource_id}.gain",
                "RESOURCE_GAIN_UNRESOLVED",
                list(resource.gained_by_slots),
            )
        if resource.spent_by_slots and not path["consumer_event_ids"]:
            _issue(
                questions,
                f"resources.{resource.resource_id}.spend",
                "RESOURCE_SPEND_UNRESOLVED",
                list(resource.spent_by_slots),
            )
    if not questions:
        try:
            _, _, issues = _lightweight_stage_b_plan(concept, document)
        except ValidationError as error:
            issues = [
                {"field_path": ".".join(map(str, item["loc"])), "rule_code": item["msg"]}
                for item in error.errors(
                    include_input=False, include_context=False, include_url=False
                )
            ]
        for issue in issues:
            _issue(questions, issue["field_path"], "EXISTING_B1_REJECTED", issue["rule_code"])
    schema = _b1_schema(concept, rules)
    event_schema = {
        "$defs": schema["$defs"],
        **schema["properties"]["events"]["items"],
    }
    event_validator = Draft202012Validator(event_schema)
    invalid_event_indices = [
        index
        for index, event in enumerate(document["events"])
        if not event_validator.is_valid(event)
    ]
    return {
        "status": "NEEDS_DECISION"
        if questions
        else "READY_FOR_B2_WITH_GAPS"
        if gaps
        else "READY_FOR_B2",
        "b1_plan": None if questions else document,
        "draft_mapping": document,
        "questions": questions,
        "decision_risks": [
            {"action": choice.action, "window": choice.window, **choice.risk.model_dump()}
            for choice in intent.choices
            if choice.risk is not None
        ],
        "native_event_count": len(events) - len(gaps),
        "gap_event_count": len(gaps),
        "schema_valid_event_count": len(events) - len(invalid_event_indices),
        "invalid_event_indices": invalid_event_indices,
        "missing_capabilities": sorted({item["capability"] for item in gap_provenance}),
        "runtime_gap_provenance": gap_provenance,
        "resource_binding_provenance": binding_provenance,
    }


def _map_v2_intent(
    concept: CombatSkillKitConceptIRV2,
    intent: MechanismIntent | CombatSkillKitMechanismIntentV2,
    *,
    frozen_bindings: dict | None = None,
) -> dict:
    """Map either saved V1 intent or the typed-reference V2 contract."""
    if not isinstance(intent, CombatSkillKitMechanismIntentV2):
        return _map_v1_intent(concept, intent)

    authoritative = _stage_a_intent_bindings(concept)
    binding_mismatch = frozen_bindings is not None and frozen_bindings != authoritative
    questions = []
    if binding_mismatch:
        _issue(
            questions,
            "frozen_bindings",
            "STAGE_A_BINDINGS_MISMATCH",
            "Mapping uses bindings recomputed from the saved Stage A concept.",
            category="DESIGN_CONFLICT",
        )

    def index_rows(rows, key, field):
        indexed = {}
        for item in rows:
            reference = item.get(key)
            if not isinstance(reference, str) or reference in indexed:
                _issue(questions, field, "STAGE_A_REFERENCE_TABLE_INVALID", reference)
                continue
            indexed[reference] = item
        return indexed

    resources = index_rows(authoritative["resources"], "resource_ref", "frozen_bindings.resources")
    features = index_rows(authoritative["features"], "feature_ref", "frozen_bindings.features")
    choices = index_rows(authoritative["choices"], "choice_ref", "frozen_bindings.choices")
    team_synergies = index_rows(
        authoritative["team_synergies"], "team_synergy_ref", "frozen_bindings.team_synergies"
    )
    runtime_gaps = index_rows(
        authoritative["runtime_gaps"], "gap_ref", "frozen_bindings.runtime_gaps"
    )

    state_ids = [state.state_ref for state in intent.states]
    state_refs = set(state_ids)
    if len(state_refs) != len(state_ids):
        _issue(questions, "states", "STATE_REFERENCE_NOT_UNIQUE", state_ids)

    normalized_effects = []
    normalized_effects_by_ref = {}
    gap_id_overrides = {}
    gap_sources = {}
    binding_source_overrides = {}
    feature_effect_refs = {feature_ref: [] for feature_ref in features}
    team_synergy_effect_refs = {synergy_ref: [] for synergy_ref in team_synergies}

    for source_index, effect in enumerate(intent.effects):
        field = f"effects[{source_index}]"
        if effect.effect_ref in normalized_effects_by_ref:
            _issue(questions, f"{field}.effect_ref", "EFFECT_REFERENCE_NOT_UNIQUE", effect.effect_ref)
            continue

        resource_id = None
        binding_source = None
        if effect.resource_ref is not None:
            resource = resources.get(effect.resource_ref)
            if resource is None:
                _issue(
                    questions,
                    f"{field}.resource_ref",
                    "STAGE_A_RESOURCE_REFERENCE_UNKNOWN",
                    effect.resource_ref,
                )
                continue
            resource_id = resource["resource_id"]
            binding_source = "stage_a_resource_ref"

        state_id = effect.state_ref
        if state_id is not None and state_id not in state_refs:
            _issue(
                questions,
                f"{field}.state_ref",
                "STATE_REFERENCE_UNDECLARED",
                state_id,
            )
            continue

        gap_text = effect.gap
        if effect.gap_ref is not None:
            gap = runtime_gaps.get(effect.gap_ref)
            if gap is None:
                _issue(
                    questions,
                    f"{field}.gap_ref",
                    "STAGE_A_GAP_REFERENCE_UNKNOWN",
                    effect.gap_ref,
                )
                continue
            allowed_kinds = gap.get("kind")
            if isinstance(allowed_kinds, str):
                allowed_kinds = [allowed_kinds]
            event_kind = _KINDS[effect.effect]
            if (
                (gap.get("slot") is not None and gap["slot"] != effect.slot)
                or (allowed_kinds is not None and event_kind not in allowed_kinds)
            ):
                _issue(
                    questions,
                    f"{field}.gap_ref",
                    "STAGE_A_GAP_BINDING_CONFLICT",
                    {
                        "gap_ref": effect.gap_ref,
                        "slot": effect.slot,
                        "event_kind": event_kind,
                        "allowed_slot": gap.get("slot"),
                        "allowed_kinds": allowed_kinds,
                    },
                    category="DESIGN_CONFLICT",
                )
                continue
            gap_text = gap["design_intent"]

        effect_row = effect.model_dump(mode="json")
        for key in (
            "effect_ref",
            "resource_ref",
            "state_ref",
            "gap_ref",
            "feature_refs",
            "team_synergy_refs",
        ):
            effect_row.pop(key, None)
        effect_row["on"] = resource_id or state_id
        effect_row["gap"] = gap_text
        normalized_index = len(normalized_effects)
        normalized_effects.append(effect_row)
        normalized_effects_by_ref[effect.effect_ref] = effect_row
        if binding_source is not None:
            binding_source_overrides[normalized_index] = binding_source
        if effect.gap_ref is not None:
            gap_id_overrides[normalized_index] = runtime_gaps[effect.gap_ref]["gap_id"]
            gap_sources[normalized_index] = {
                "source": "stage_a_frozen_binding",
                "source_ref": effect.gap_ref,
            }
        for feature_ref in effect.feature_refs:
            if feature_ref not in features:
                _issue(
                    questions,
                    f"{field}.feature_refs",
                    "STAGE_A_FEATURE_REFERENCE_UNKNOWN",
                    feature_ref,
                )
            else:
                feature_effect_refs[feature_ref].append(effect.effect_ref)
        for synergy_ref in effect.team_synergy_refs:
            if synergy_ref not in team_synergies:
                _issue(
                    questions,
                    f"{field}.team_synergy_refs",
                    "STAGE_A_TEAM_SYNERGY_REFERENCE_UNKNOWN",
                    synergy_ref,
                )
            else:
                team_synergy_effect_refs[synergy_ref].append(effect.effect_ref)

    for synergy_ref, effect_refs in team_synergy_effect_refs.items():
        if not effect_refs:
            _issue(
                questions,
                "effects",
                "STAGE_A_TEAM_SYNERGY_UNBOUND",
                synergy_ref,
                category="DESIGN_CONFLICT",
            )

    normalized_states = [
        {
            "state_id": state.state_ref,
            "name": state.name,
            "purpose": state.purpose,
            "lifetime": state.lifetime,
            "ends_when": state.ends_when,
        }
        for state in intent.states
    ]

    normalized_choices = []
    used_choice_refs = set()
    choice_effect_refs = {}
    choice_opportunity_cost_refs = {}
    for index, choice in enumerate(intent.choices):
        field = f"choices[{index}]"
        source_choice = choices.get(choice.choice_ref)
        if source_choice is None:
            _issue(
                questions,
                f"{field}.choice_ref",
                "STAGE_A_CHOICE_REFERENCE_UNKNOWN",
                choice.choice_ref,
            )
            continue
        if choice.choice_ref in used_choice_refs:
            _issue(
                questions,
                f"{field}.choice_ref",
                "STAGE_A_CHOICE_REFERENCE_DUPLICATE",
                choice.choice_ref,
            )
            continue
        used_choice_refs.add(choice.choice_ref)
        source_opportunity_cost = source_choice.get("opportunity_cost")
        expected_cost_ref = source_choice.get("opportunity_cost_ref")
        if not isinstance(source_opportunity_cost, str) or not source_opportunity_cost.strip():
            _issue(
                questions,
                f"frozen_bindings.choices.{choice.choice_ref}.opportunity_cost",
                "STAGE_A_OPPORTUNITY_COST_MISSING",
                choice.choice_ref,
                category="DESIGN_CONFLICT",
            )
        if choice.opportunity_cost_ref != expected_cost_ref:
            _issue(
                questions,
                f"{field}.opportunity_cost_ref",
                "STAGE_A_OPPORTUNITY_COST_REFERENCE_MISMATCH",
                {
                    "choice_ref": choice.choice_ref,
                    "expected": expected_cost_ref,
                    "actual": choice.opportunity_cost_ref,
                },
                category="DESIGN_CONFLICT",
            )
        step_rows = []
        resolved_effect_refs = []
        for step_index, step in enumerate(choice.steps):
            effect_row = normalized_effects_by_ref.get(step.effect_ref)
            if effect_row is None:
                _issue(
                    questions,
                    f"{field}.steps[{step_index}].effect_ref",
                    "CHOICE_EFFECT_REFERENCE_UNRESOLVED",
                    step.effect_ref,
                )
                continue
            step_rows.append(
                {
                    "slot": effect_row["slot"],
                    "effect": effect_row["effect"],
                    "on": effect_row["on"],
                    "when": effect_row["when"],
                    "mode": effect_row["mode"],
                }
            )
            resolved_effect_refs.append(step.effect_ref)
        choice_row = choice.model_dump(mode="json")
        for key in ("choice_ref", "opportunity_cost_ref", "window_state_ref", "steps"):
            choice_row.pop(key, None)
        choice_row.update(
            action=source_choice["action"],
            window=choice.window_state_ref,
            steps=step_rows,
        )
        normalized_choices.append(choice_row)
        choice_effect_refs[choice.choice_ref] = resolved_effect_refs
        choice_opportunity_cost_refs[choice.choice_ref] = choice.opportunity_cost_ref

    if used_choice_refs != set(choices):
        _issue(
            questions,
            "choices",
            "STAGE_A_CHOICE_SET_INCOMPLETE",
            {"missing": sorted(set(choices) - used_choice_refs)},
            category="DESIGN_CONFLICT",
        )

    normalized_features = []
    used_feature_refs = set()
    for index, feature in enumerate(intent.feature_bindings):
        field = f"feature_bindings[{index}]"
        source_feature = features.get(feature.feature_ref)
        if source_feature is None:
            _issue(
                questions,
                f"{field}.feature_ref",
                "STAGE_A_FEATURE_REFERENCE_UNKNOWN",
                feature.feature_ref,
            )
            continue
        if feature.feature_ref in used_feature_refs:
            _issue(
                questions,
                f"{field}.feature_ref",
                "STAGE_A_FEATURE_REFERENCE_DUPLICATE",
                feature.feature_ref,
            )
            continue
        used_feature_refs.add(feature.feature_ref)
        normalized_features.append(
            {
                "feature": source_feature["feature_id"],
                "slots": feature.slots,
                "promise": feature.promise,
            }
        )
    if used_feature_refs != set(features):
        _issue(
            questions,
            "feature_bindings",
            "STAGE_A_FEATURE_SET_INCOMPLETE",
            {"missing": sorted(set(features) - used_feature_refs)},
            category="DESIGN_CONFLICT",
        )

    normalized = MechanismIntent.model_validate(
        {
            "schema_version": COMBAT_SKILLKIT_MECHANISM_INTENT_V1,
            "roles": intent.roles.model_dump(mode="json"),
            "effects": normalized_effects,
            "states": normalized_states,
            "choices": normalized_choices,
            "features": normalized_features,
        }
    )
    mapping = _map_v1_intent(
        concept,
        normalized,
        extra_questions=questions,
        gap_id_overrides=gap_id_overrides,
        gap_sources=gap_sources,
        binding_source_overrides=binding_source_overrides,
    )

    event_ids = {event["event_id"] for event in mapping["draft_mapping"]["events"]}
    feature_binding_provenance = []
    for feature_ref, source_feature in features.items():
        effect_refs = feature_effect_refs[feature_ref]
        mapped_event_ids = []
        for effect_ref in effect_refs:
            effect_row = normalized_effects_by_ref.get(effect_ref)
            if effect_row is None:
                continue
            event_id = _stable_event_id(
                _Effect.model_validate(effect_row), resolved_on=effect_row.get("on")
            )
            if event_id in event_ids:
                mapped_event_ids.append(event_id)
        feature_binding_provenance.append(
            {
                "feature_ref": feature_ref,
                "feature_id": source_feature["feature_id"],
                "effect_refs": effect_refs,
                "event_ids": mapped_event_ids,
            }
        )
    mapping["feature_binding_provenance"] = feature_binding_provenance
    team_synergy_binding_provenance = []
    for synergy_ref, source_synergy in team_synergies.items():
        effect_refs = team_synergy_effect_refs[synergy_ref]
        event_ids = []
        for effect_ref in effect_refs:
            effect_row = normalized_effects_by_ref.get(effect_ref)
            if effect_row is None:
                continue
            event_id = _stable_event_id(
                _Effect.model_validate(effect_row), resolved_on=effect_row.get("on")
            )
            if event_id in event_ids:
                continue
            if event_id in {event["event_id"] for event in mapping["draft_mapping"]["events"]}:
                event_ids.append(event_id)
        team_synergy_binding_provenance.append(
            {
                "team_synergy_ref": synergy_ref,
                "trigger": source_synergy.get("trigger"),
                "source_effect": source_synergy.get("effect"),
                "source_limitation": source_synergy.get("limitation"),
                "effect_refs": effect_refs,
                "event_ids": event_ids,
            }
        )
    mapping["team_synergy_binding_provenance"] = team_synergy_binding_provenance
    mapping["choice_binding_provenance"] = [
        {
            "choice_ref": choice_ref,
            "choice_action": choices[choice_ref]["action"],
            "opportunity_cost_ref": choice_opportunity_cost_refs[choice_ref],
            "source_opportunity_cost": choices[choice_ref].get("opportunity_cost"),
            "source_consequence": choices[choice_ref].get("consequence"),
            "effect_refs": effect_refs,
        }
        for choice_ref, effect_refs in choice_effect_refs.items()
    ]
    mapping["state_binding_provenance"] = [
        {"state_ref": state.state_ref, "state_id": state.state_ref, "source": "model_declared"}
        for state in intent.states
    ]
    return mapping


def map_intent(
    concept: CombatSkillKitConceptIRV2,
    intent: MechanismIntent | CombatSkillKitMechanismIntentV2,
    *,
    frozen_bindings: dict | None = None,
) -> dict:
    """Use Stage A references for V2 while retaining read-only V1 replay."""
    if isinstance(intent, CombatSkillKitMechanismIntentV2):
        return _map_v2_intent(concept, intent, frozen_bindings=frozen_bindings)
    return _map_v1_intent(concept, intent)


class LocalIntentRevisionConflict(ValueError):
    """A human-authored local patch does not match its source or approved scope."""


_LOCAL_REVISION_SCHEMA = "combat_skillkit_mechanism_intent_local_revision_v1"
_LOCAL_REVISION_PATH = re.compile(
    r"^/(?:"
    r"effects/(?:\d+)/(?:resource_ref|state_ref|when|mode|reacting_to|collaboration|"
    r"team_synergy_refs|benefit|gap_ref|gap|alternate_moments|text)|"
    r"effects/-|"
    r"states/(?:\d+)/(?:name|purpose|lifetime|ends_when)|states/-|"
    r"choices/(?:\d+)/(?:window_state_ref|condition|benefit|steps|risk/(?:kind|consequence))|"
    r"choices/(?:\d+)/steps/-"
    r")$"
)


def _canonical_document_sha256(document: Mapping[str, Any]) -> str:
    serialized = json.dumps(
        document,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _validation_path(location) -> str:
    path = ""
    for item in location:
        if isinstance(item, int):
            path += f"[{item}]"
        else:
            path += ("." if path else "") + str(item)
    return path or "document"


def _read_dot_path(document: Any, field_path: str) -> Any:
    current = document
    for name, index in re.findall(r"([A-Za-z_][A-Za-z0-9_]*)(?:\[(\d+)\])?", field_path):
        if not isinstance(current, Mapping) or name not in current:
            return None
        current = current[name]
        if index:
            position = int(index)
            if not isinstance(current, list) or position >= len(current):
                return None
            current = current[position]
    return copy.deepcopy(current)


def _dot_path_to_pointer(field_path: str) -> str:
    tokens = []
    for name, index in re.findall(r"([A-Za-z_][A-Za-z0-9_]*)(?:\[(\d+)\])?", field_path):
        tokens.append(name)
        if index:
            tokens.append(index)
    return "/" + "/".join(token.replace("~", "~0").replace("/", "~1") for token in tokens)


def _diagnostic_groups(issues: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[str, dict[str, Any]] = {}
    for item in issues:
        root = item.get("root_cause_id") or f"{item['code']}:{item['field_path']}"
        group = groups.setdefault(
            root,
            {"root_cause_id": root, "issue_codes": [], "field_paths": [], "statuses": []},
        )
        for key, value in (
            ("issue_codes", item["code"]),
            ("field_paths", item["field_path"]),
            ("statuses", item.get("status", "CONFIRMED")),
        ):
            if value not in group[key]:
                group[key].append(value)
    return list(groups.values())


def _diagnostic_revision_items(
    document: Mapping[str, Any], issues: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Give each grouped cause a bounded human decision and exact source values."""
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in issues:
        if item.get("status") == "UNVERIFIED":
            continue
        root = item.get("root_cause_id") or f"{item['code']}:{item['field_path']}"
        grouped[root].append(item)

    result = []
    for root, entries in grouped.items():
        paths = list(dict.fromkeys(item["field_path"] for item in entries))
        first = entries[0]
        code = first["code"]
        suggested = []
        required = first.get("required_design_information")
        impact = first.get("dependency_impact")
        effect_indices = list(
            dict.fromkeys(
                match.group(1)
                for path in paths
                if (match := re.search(r"(?:^|\.)effects\[(\d+)\]", path))
            )
        )
        choice_indices = list(
            dict.fromkeys(
                match.group(1)
                for path in paths
                if (match := re.search(r"(?:^|\.)choices\[(\d+)\]", path))
            )
        )
        if code in {"EFFECT_REFERENCE_NAMESPACE_CONFLICT", "RESOURCE_SPEND_SEMANTICS_UNVERIFIED"}:
            effect_path = f"/effects/{effect_indices[0]}" if effect_indices else "/effects/-"
            suggested = [
                f"{effect_path}/resource_ref",
                f"{effect_path}/state_ref",
                "/effects/-",
            ]
            required = (
                "确认该意图只表示回响 State 消费，还是同时需要独立的 echo_count 消费事件；"
                "如需双操作，由人工新增独立 effect 并更新每条相关选择路径。"
            )
            impact = "影响 echo_count 消费闭环、echo_window 消费及所有引用该效果的 Choice 步骤。"
        elif code == "CHOICE_WINDOW_CREATOR_NOT_IN_PATH":
            suggested = [f"/choices/{index}/steps" for index in choice_indices]
            required = "确认两条路径是否都从回响创建事件之后开始，并确定等待/兑现事件的先后顺序。"
            impact = "影响 State 创建先后、等待窗口和选择分支的可达性。"
        elif code == "REACTION_PREREQUISITES_UNRESOLVED":
            effect_path = f"/effects/{effect_indices[0]}" if effect_indices else "/effects"
            suggested = [
                f"{effect_path}/reacting_to",
                f"{effect_path}/when",
                f"{effect_path}/mode",
            ]
            required = "确认 Q 反应由哪个已存在技能触发、采用哪种合法时点以及适用的 Q 模式。"
            impact = "影响 Q 的反应来源、轴模式和后续打击事件是否有合法 Runtime 路径。"
        elif code == "Q_MODE_BINDING_UNRESOLVED":
            effect_path = f"/effects/{effect_indices[0]}" if effect_indices else "/effects"
            suggested = [f"{effect_path}/mode"]
            required = "确认该 Q 效果属于哪个已声明的 Q 模式。"
            impact = "影响 Q 效果是否满足该模式的前提与事件编排规则。"
        elif code == "SUPPORT_COORDINATION_UNRESOLVED":
            effect_path = f"/effects/{effect_indices[0]}" if effect_indices else "/effects"
            suggested = [
                f"{effect_path}/collaboration",
                f"{effect_path}/when",
                f"{effect_path}/benefit",
            ]
            required = "确认 Support 协同的关联技能、触发方式及其与队伍协同收益的关系。"
            impact = "影响 Support 切入/跟进触发，以及 Stage A team synergy 的归属。"
        elif code == "MOMENT_UNRESOLVED":
            effect_path = f"/effects/{effect_indices[0]}" if effect_indices else "/effects"
            suggested = [f"{effect_path}/when", f"{effect_path}/alternate_moments"]
            required = "确认唯一的效果时点，并确认该 GAP 是否覆盖此 effect 类型与技能槽。"
            impact = "影响事件映射、Gap provenance 和选择路径的确定性顺序。"
        elif code == "RUNTIME_GAP_EFFECT_BINDING_CONFLICT":
            effect_path = f"/effects/{effect_indices[0]}" if effect_indices else "/effects"
            suggested = [f"{effect_path}/gap_ref", f"{effect_path}/gap"]
            required = "确认当前 Runtime GAP 是否覆盖该 effect 类型与技能槽；不能将未支持机制改写为普通动作。"
            impact = "影响 Runtime GAP provenance 和 B2 是否保留原设计提案。"
        else:
            required = required or "补足该字段所需的设计决定；工具不会从自由文本推测。"
            impact = impact or "可能影响依赖该字段的事件映射或 Choice 路径。"
            suggested = [_dot_path_to_pointer(path) for path in paths]
        result.append(
            {
                "root_cause_id": root,
                "issue_codes": list(dict.fromkeys(item["code"] for item in entries)),
                "source_paths": paths,
                "original_values": {path: _read_dot_path(document, path) for path in paths},
                "cause": first["detail"],
                "required_design_information": required,
                "suggested_change_scope": list(dict.fromkeys(suggested)),
                "dependency_impact": impact,
                "resolution": "HUMAN_DECISION_REQUIRED",
            }
        )
    return result


def diagnose_v2_intent_document(
    concept: CombatSkillKitConceptIRV2,
    document: Mapping[str, Any],
    *,
    source_identity: Mapping[str, str] | None = None,
    artifact: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Inspect V2 fields independently while keeping the official gate strict.

    A schema-invalid document is never passed to the whole-document mapper. The
    partial checks only report facts verifiable from valid components and the
    frozen Stage A bindings; unresolved relations stay explicit.
    """
    original = copy.deepcopy(dict(document)) if isinstance(document, Mapping) else document
    schema = CombatSkillKitMechanismIntentV2.model_json_schema()
    if isinstance(original, dict):
        json_errors = sorted(
            Draft202012Validator(schema).iter_errors(original),
            key=lambda error: (list(map(str, error.absolute_path)), error.message),
        )
    else:
        json_errors = [None]

    issues: list[dict[str, Any]] = []
    issue_keys: set[tuple[str, str]] = set()

    def add_issue(
        field_path: str,
        code: str,
        detail: Any,
        *,
        category: str,
        status: str = "CONFIRMED",
        root_cause_id: str | None = None,
        required_design_information: str | None = None,
        dependency_impact: str | None = None,
    ) -> None:
        key = (field_path, code)
        if key in issue_keys:
            return
        issue_keys.add(key)
        issues.append(
            {
                "field_path": field_path,
                "code": code,
                "category": category,
                "status": status,
                "detail": detail,
                "root_cause_id": root_cause_id,
                "required_design_information": required_design_information,
                "dependency_impact": dependency_impact,
            }
        )

    for error in json_errors:
        if error is None:
            add_issue(
                "document",
                "JSON_SCHEMA_ROOT_TYPE_INVALID",
                "The response root must be a JSON object.",
                category="SCHEMA_ERROR",
            )
        else:
            add_issue(
                _validation_path(error.absolute_path),
                "JSON_SCHEMA_INVALID",
                error.message,
                category="SCHEMA_ERROR",
            )

    root_instance = None
    if isinstance(original, dict):
        try:
            root_instance = CombatSkillKitMechanismIntentV2.model_validate(original)
        except ValidationError as error:
            for error_item in error.errors(include_url=False):
                path = _validation_path(error_item.get("loc", ()))
                raw_effect = _read_dot_path(original, path)
                if (
                    isinstance(raw_effect, Mapping)
                    and raw_effect.get("effect") in {"open", "consume", "clear", "react"}
                    and raw_effect.get("resource_ref") is not None
                    and raw_effect.get("state_ref") is not None
                ):
                    code = "EFFECT_REFERENCE_NAMESPACE_CONFLICT"
                    root = f"effect_namespace:{path}"
                    detail = {
                        "message": error_item.get("msg"),
                        "effect": raw_effect.get("effect"),
                        "resource_ref": raw_effect.get("resource_ref"),
                        "state_ref": raw_effect.get("state_ref"),
                    }
                else:
                    code = "PYDANTIC_SCHEMA_INVALID"
                    root = f"pydantic:{path}"
                    detail = {"message": error_item.get("msg"), "type": error_item.get("type")}
                add_issue(
                    path,
                    code,
                    detail,
                    category="SCHEMA_ERROR",
                    root_cause_id=root,
                )

    valid_components: dict[str, Any] = {
        "roles": None,
        "effects": {},
        "states": {},
        "choices": {},
        "feature_bindings": {},
    }
    component_models = (
        ("roles", _Roles),
        ("effects", _EffectV2),
        ("states", _StateV2),
        ("choices", _ChoiceV2),
        ("feature_bindings", _FeatureBindingV2),
    )
    if isinstance(original, dict):
        for field_name, model in component_models:
            value = original.get(field_name)
            if field_name == "roles":
                try:
                    valid_components[field_name] = model.model_validate(value)
                except ValidationError:
                    pass
                continue
            if not isinstance(value, list):
                continue
            for index, row in enumerate(value):
                try:
                    valid_components[field_name][index] = model.model_validate(row)
                except ValidationError as error:
                    if (
                        field_name == "effects"
                        and isinstance(row, Mapping)
                        and row.get("effect") in {"open", "consume", "clear", "react"}
                        and row.get("resource_ref") is not None
                        and row.get("state_ref") is not None
                    ):
                        add_issue(
                            f"effects[{index}]",
                            "EFFECT_REFERENCE_NAMESPACE_CONFLICT",
                            {
                                "message": error.errors(include_url=False)[0].get("msg"),
                                "resource_ref": row.get("resource_ref"),
                                "state_ref": row.get("state_ref"),
                            },
                            category="SCHEMA_ERROR",
                            root_cause_id=f"effect_namespace:effects[{index}]",
                        )
                    add_issue(
                        f"{field_name}[{index}]",
                        "COMPONENT_FIELDS_UNVERIFIED",
                        "This component failed its own strict typed validation.",
                        category="UNVERIFIED",
                        status="UNVERIFIED",
                        root_cause_id=(
                            f"effect_namespace:{field_name}[{index}]"
                            if field_name == "effects"
                            and isinstance(row, Mapping)
                            and row.get("effect") in {"open", "consume", "clear", "react"}
                            and row.get("resource_ref") is not None
                            and row.get("state_ref") is not None
                            else f"component:{field_name}[{index}]"
                        ),
                    )

    authoritative = _stage_a_intent_bindings(concept)
    resources = {row["resource_ref"]: row for row in authoritative["resources"]}
    features = {row["feature_ref"]: row for row in authoritative["features"]}
    frozen_choices = {row["choice_ref"]: row for row in authoritative["choices"]}
    synergies = {row["team_synergy_ref"]: row for row in authoritative["team_synergies"]}
    gaps = {row["gap_ref"]: row for row in authoritative["runtime_gaps"]}

    raw_effects = original.get("effects", []) if isinstance(original, dict) else []
    raw_states = original.get("states", []) if isinstance(original, dict) else []
    raw_choices = original.get("choices", []) if isinstance(original, dict) else []
    raw_effects = raw_effects if isinstance(raw_effects, list) else []
    raw_states = raw_states if isinstance(raw_states, list) else []
    raw_choices = raw_choices if isinstance(raw_choices, list) else []
    state_refs = {
        row.get("state_ref")
        for row in raw_states
        if isinstance(row, Mapping) and isinstance(row.get("state_ref"), str)
    }
    effect_by_ref: dict[str, dict[str, Any]] = {}
    for index, row in enumerate(raw_effects):
        if not isinstance(row, Mapping):
            continue
        effect_ref = row.get("effect_ref")
        if isinstance(effect_ref, str):
            if effect_ref in effect_by_ref:
                add_issue(
                    f"effects[{index}].effect_ref",
                    "EFFECT_REFERENCE_NOT_UNIQUE",
                    effect_ref,
                    category="REFERENCE_ERROR",
                )
            else:
                effect_by_ref[effect_ref] = dict(row)

        effect = row.get("effect")
        slot = row.get("slot")
        resource_ref = row.get("resource_ref")
        state_ref = row.get("state_ref")
        if isinstance(resource_ref, str) and resource_ref not in resources:
            add_issue(
                f"effects[{index}].resource_ref",
                "STAGE_A_RESOURCE_REFERENCE_UNKNOWN",
                resource_ref,
                category="REFERENCE_ERROR",
            )
        elif isinstance(resource_ref, str) and slot not in (
            resources[resource_ref].get("gained_by_slots", [])
            if effect == "gain"
            else resources[resource_ref].get("spent_by_slots", [])
        ):
            add_issue(
                f"effects[{index}].resource_ref",
                "RESOURCE_OWNER_CONFLICT",
                {"resource_ref": resource_ref, "slot": slot, "effect": effect},
                category="REFERENCE_ERROR",
            )
        if isinstance(state_ref, str) and state_ref not in state_refs:
            add_issue(
                f"effects[{index}].state_ref",
                "STATE_REFERENCE_UNDECLARED",
                state_ref,
                category="REFERENCE_ERROR",
            )
        for field_name, known in (("feature_refs", features), ("team_synergy_refs", synergies)):
            refs = row.get(field_name, [])
            if not isinstance(refs, list):
                continue
            for ref in refs:
                if isinstance(ref, str) and ref not in known:
                    add_issue(
                        f"effects[{index}].{field_name}",
                        f"STAGE_A_{field_name.upper()}_REFERENCE_UNKNOWN",
                        ref,
                        category="REFERENCE_ERROR",
                    )
        gap_ref = row.get("gap_ref")
        if isinstance(gap_ref, str):
            gap = gaps.get(gap_ref)
            if gap is None:
                add_issue(
                    f"effects[{index}].gap_ref",
                    "STAGE_A_GAP_REFERENCE_UNKNOWN",
                    gap_ref,
                    category="REFERENCE_ERROR",
                )
            else:
                allowed_kinds = gap.get("kind")
                if isinstance(allowed_kinds, str):
                    allowed_kinds = [allowed_kinds]
                mapped_kind = _KINDS.get(effect) if isinstance(effect, str) else None
                if (
                    (gap.get("slot") is not None and gap["slot"] != slot)
                    or (
                        allowed_kinds is not None
                        and mapped_kind not in allowed_kinds
                    )
                ):
                    add_issue(
                        f"effects[{index}].gap_ref",
                        "RUNTIME_GAP_EFFECT_BINDING_CONFLICT",
                        {
                            "gap_ref": gap_ref,
                            "effect": effect,
                            "slot": slot,
                            "allowed_kinds": allowed_kinds,
                            "allowed_slot": gap.get("slot"),
                        },
                        category="REFERENCE_ERROR",
                        root_cause_id=f"gap_binding:{index}:{gap_ref}",
                    )
        if effect == "consume" and resource_ref is not None and state_ref is not None:
            add_issue(
                f"effects[{index}]",
                "RESOURCE_AND_STATE_CONSUMPTION_NOT_SEPARATED",
                {
                    "effect_ref": effect_ref,
                    "resource_ref": resource_ref,
                    "state_ref": state_ref,
                    "detail": "The V2 contract requires a separate resource spend effect and state consume effect.",
                },
                category="CAUSALITY_MISSING",
                root_cause_id=f"effect_namespace:effects[{index}]",
                required_design_information=(
                    "Confirm whether both counters are consumed at the same crossing. If both are intended, "
                    "a human must add a distinct spend effect and include it in the relevant Choice paths."
                ),
                dependency_impact="Affects echo_count consumption, echo_window consumption, and both Choice paths.",
            )
        alternatives = row.get("alternate_moments", [])
        moments = {
            moment for moment in alternatives if isinstance(moment, str)
        } if isinstance(alternatives, list) else set()
        if isinstance(row.get("when"), str):
            moments.add(row["when"])
        if not isinstance(row.get("when"), str) or len(moments) != 1:
            add_issue(
                f"effects[{index}].when",
                "MOMENT_UNRESOLVED",
                {"when": row.get("when"), "alternate_moments": row.get("alternate_moments", [])},
                category="DESIGN_PENDING",
                status="NEEDS_HUMAN_INPUT",
                root_cause_id=f"moment:{effect_ref or index}",
                required_design_information="Select one intended trigger moment; the mapper will not choose among alternatives.",
                dependency_impact="Affects event lowering, Runtime GAP binding, and all paths that reference this effect.",
            )
        if effect == "react" and (
            row.get("when") != "own_impact"
            or not row.get("reacting_to")
            or row.get("mode") is not None
        ):
            add_issue(
                f"effects[{index}]",
                "REACTION_PREREQUISITES_UNRESOLVED",
                {
                    "when": row.get("when"),
                    "reacting_to": row.get("reacting_to", []),
                    "mode": row.get("mode"),
                },
                category="DESIGN_PENDING",
                status="NEEDS_HUMAN_INPUT",
                root_cause_id=f"reaction:{effect_ref or index}",
                required_design_information="Name a triggering skill slot and choose a supported reaction moment.",
                dependency_impact="The Q reaction cannot become an executable event until its source and timing are explicit.",
            )
        q_axis_timing = _TIMING.get(row.get("when"))
        if (
            slot == "q"
            and q_axis_timing in _Q_AXIS_TIMING_FIELDS
            and row.get("mode") is None
        ):
            role = valid_components["roles"]
            q_role = getattr(role, "q", None) if role is not None else None
            if q_role is not None and q_role.modes:
                add_issue(
                    f"effects[{index}].mode",
                    "Q_MODE_BINDING_UNRESOLVED",
                    {"effect_ref": effect_ref, "declared_modes": [item.name for item in q_role.modes]},
                    category="DESIGN_PENDING",
                    status="NEEDS_HUMAN_INPUT",
                    root_cause_id=f"q_mode:{effect_ref or index}",
                )
        if slot == "support" and effect == "assist" and (
            row.get("collaboration") is None or not row.get("benefit")
        ):
            add_issue(
                f"effects[{index}]",
                "SUPPORT_COORDINATION_UNRESOLVED",
                {
                    "collaboration": row.get("collaboration"),
                    "benefit": row.get("benefit"),
                    "team_synergy_refs": row.get("team_synergy_refs", []),
                    "when": row.get("when"),
                },
                category="DESIGN_PENDING",
                status="NEEDS_HUMAN_INPUT",
                root_cause_id=f"support:{effect_ref or index}",
                required_design_information="Identify the collaborating skill and how the Support trigger produces its stated benefit.",
                dependency_impact="Affects Support trigger eligibility and Stage A team synergy attribution.",
            )

    # Stage A requires a legal consumer slot for each Resource. A malformed
    # dual-namespace effect cannot be counted as a spend or be split by tooling.
    for resource_ref, resource in resources.items():
        spent_slots = set(resource.get("spent_by_slots", []))
        if not spent_slots:
            continue
        mapped_spenders = [
            row
            for index, row in enumerate(raw_effects)
            if index in valid_components["effects"]
            and isinstance(row, Mapping)
            and row.get("effect") == "spend"
            and row.get("resource_ref") == resource_ref
            and row.get("slot") in spent_slots
        ]
        if not mapped_spenders:
            composite = next(
                (
                    index
                    for index, row in enumerate(raw_effects)
                    if isinstance(row, Mapping)
                    and row.get("resource_ref") == resource_ref
                    and row.get("state_ref") is not None
                ),
                None,
            )
            add_issue(
                f"effects[{composite}].resource_ref" if composite is not None else "effects",
                "RESOURCE_SPEND_SEMANTICS_UNVERIFIED",
                {"resource_ref": resource_ref, "authorized_spend_slots": sorted(spent_slots)},
                category="CAUSALITY_MISSING",
                status="UNVERIFIED",
                root_cause_id=(f"effect_namespace:effects[{composite}]" if composite is not None else f"resource_spend:{resource_ref}"),
                required_design_information=(
                    "The resource has no independently valid spend effect. Decide whether the composite effect "
                    "represents both a State consume and a Resource spend; do not infer or split it automatically."
                ),
                dependency_impact="The Stage A resource-consumption path remains unverified until an explicit spend is authored.",
            )

    for index, row in enumerate(raw_choices):
        if not isinstance(row, Mapping):
            continue
        choice_ref = row.get("choice_ref")
        frozen = frozen_choices.get(choice_ref) if isinstance(choice_ref, str) else None
        if isinstance(choice_ref, str) and frozen is None:
            add_issue(
                f"choices[{index}].choice_ref",
                "STAGE_A_CHOICE_REFERENCE_UNKNOWN",
                choice_ref,
                category="REFERENCE_ERROR",
            )
        elif frozen is not None and row.get("opportunity_cost_ref") != frozen.get(
            "opportunity_cost_ref"
        ):
            add_issue(
                f"choices[{index}].opportunity_cost_ref",
                "STAGE_A_OPPORTUNITY_COST_REFERENCE_MISMATCH",
                {
                    "choice_ref": choice_ref,
                    "expected": frozen.get("opportunity_cost_ref"),
                    "actual": row.get("opportunity_cost_ref"),
                },
                category="REFERENCE_ERROR",
            )
        steps = row.get("steps", [])
        step_refs = [
            step.get("effect_ref")
            for step in steps
            if isinstance(step, Mapping) and isinstance(step.get("effect_ref"), str)
        ] if isinstance(steps, list) else []
        unknown_steps = [ref for ref in step_refs if ref not in effect_by_ref]
        if unknown_steps:
            add_issue(
                f"choices[{index}].steps",
                "CHOICE_EFFECT_REFERENCE_UNRESOLVED",
                unknown_steps,
                category="REFERENCE_ERROR",
            )
        window_ref = row.get("window_state_ref")
        if isinstance(window_ref, str):
            creators = [
                effect.get("effect_ref")
                for effect_index, effect in enumerate(raw_effects)
                if effect_index in valid_components["effects"]
                if isinstance(effect, Mapping)
                and effect.get("effect") == "open"
                and effect.get("state_ref") == window_ref
            ]
            if not creators:
                add_issue(
                    f"choices[{index}].window_state_ref",
                    "CHOICE_WINDOW_CREATOR_UNDECLARED",
                    window_ref,
                    category="CAUSALITY_MISSING",
                    status="NEEDS_HUMAN_INPUT",
                    root_cause_id=f"choice_window:{window_ref}",
                )
            elif not set(creators).intersection(step_refs):
                add_issue(
                    f"choices[{index}].steps",
                    "CHOICE_WINDOW_CREATOR_NOT_IN_PATH",
                    {"window_state_ref": window_ref, "creator_effect_refs": creators},
                    category="CAUSALITY_MISSING",
                    status="NEEDS_HUMAN_INPUT",
                    root_cause_id=f"choice_window:{window_ref}",
                    required_design_information="Decide whether this branch includes the event that creates its referenced window.",
                    dependency_impact="Without its creator, the branch cannot prove the State exists before waiting, reading, or consuming it.",
                )

    # If any component fails, the formal mapper does not receive a partial
    # document. This is an explicit boundary, not a fallback validation mode.
    mapping = None
    if root_instance is not None and not json_errors:
        mapping = map_intent(concept, root_instance, frozen_bindings=authoritative)
        for question in mapping.get("questions", []):
            field_path = question.get("field") or "document"
            add_issue(
                field_path,
                question.get("code", "MAPPER_QUESTION"),
                question.get("detail"),
                category=question.get("category", "DESIGN_PENDING"),
                status="NEEDS_HUMAN_INPUT",
                root_cause_id=f"mapper:{question.get('code')}:{field_path}",
            )
    else:
        add_issue(
            "mapping",
            "FORMAL_MAPPING_NOT_RUN",
            "The complete V2 document failed strict validation; no partial document was passed to the mapper.",
            category="UNVERIFIED",
            status="UNVERIFIED",
            root_cause_id="mapping_blocked_by_schema",
        )

    identity = dict(source_identity or {})
    identity.setdefault("stage_a_sha256", _content_sha256(concept.model_dump(mode="json")))
    identity.setdefault(
        "response_sha256",
        _canonical_document_sha256(original) if isinstance(original, Mapping) else "",
    )
    identity.setdefault("source_run_id", "offline-unbound")
    identity.setdefault("source_stage_a_run_id", "offline-unbound")
    identity.setdefault("artifact_sha256", "offline-unbound")
    return {
        "diagnostic_only": True,
        "formal_validation": (
            "SCHEMA_VALID" if root_instance is not None and not json_errors else "SCHEMA_INVALID"
        ),
        "json_schema_valid": not json_errors,
        "pydantic_valid": root_instance is not None,
        "mapping_status": mapping.get("status") if mapping is not None else "NOT_RUN_SCHEMA_INVALID",
        "b2_handoff_eligible": False,
        "source_identity": identity,
        "artifact": dict(artifact or {"status": "NOT_PROVIDED"}),
        "original_document": original,
        "stage_a_concept": concept,
        "valid_components": {
            "roles": valid_components["roles"] is not None,
            "effects": sorted(valid_components["effects"]),
            "states": sorted(valid_components["states"]),
            "choices": sorted(valid_components["choices"]),
            "feature_bindings": sorted(valid_components["feature_bindings"]),
        },
        "issues": issues,
        "root_cause_groups": _diagnostic_groups(issues),
        "revision_items": _diagnostic_revision_items(original, issues)
        if isinstance(original, Mapping)
        else [],
        "mapping": mapping,
    }


def diagnose_v2_artifact(
    snapshot: Path,
    artifact_path: Path,
    failed_run_id: str,
    *,
    artifact_store: StageResponseArtifactStore | None = None,
) -> dict[str, Any]:
    """Load and diagnose one encrypted V2 response without touching its ledger."""
    if artifact_path.is_symlink():
        raise ValueError("The supplied DPAPI Artifact must not be a symbolic link.")
    artifact_path = artifact_path.resolve(strict=True)
    if artifact_path.parent.name != "artifacts" or artifact_path.suffix != ".dpapi":
        raise ValueError("Diagnosis requires the saved isolated DPAPI Artifact.")
    source = read_stage_a_reference(snapshot)
    store = artifact_store or StageResponseArtifactStore(
        artifact_path.parent, WindowsDPAPISecretProtector()
    )
    if store.root.resolve(strict=True) != artifact_path.parent:
        raise ValueError("The Artifact Store root does not match the supplied Artifact.")
    artifact_status = store.status(artifact_path.stem, preserve_expired=True)
    stored = store.load(
        artifact_path.stem,
        expected_run_id=failed_run_id,
        preserve_expired=True,
        allow_expired=True,
    )
    if stored.get("run_id") != failed_run_id:
        raise ValueError("The DPAPI Artifact is not bound to the requested failed Run.")
    if stored.get("response_contract") != "combat_skillkit_mechanism_intent_v2":
        raise ValueError("The DPAPI Artifact does not contain a V2 mechanism-intent response.")
    raw_response = stored.get("raw_response")
    structured_output = stored.get("structured_output")
    if not isinstance(raw_response, str):
        raise ValueError("The DPAPI Artifact does not preserve the original Provider JSON text.")
    try:
        parsed = json.loads(raw_response)
    except json.JSONDecodeError as error:
        raise ValueError(f"The preserved Provider response is not JSON at character {error.pos}.") from None
    if not isinstance(parsed, dict) or parsed != structured_output:
        raise ValueError("The preserved raw response differs from the Artifact structured output.")
    artifact_sha = hashlib.sha256(artifact_path.read_bytes()).hexdigest()
    identity = {
        "source_run_id": failed_run_id,
        "source_stage_a_run_id": source["run_id"],
        "stage_a_sha256": source["stage_a_sha256"],
        "response_sha256": _canonical_document_sha256(parsed),
        "raw_response_sha256": hashlib.sha256(raw_response.encode("utf-8")).hexdigest(),
        "artifact_sha256": artifact_sha,
    }
    artifact_metadata = {
        "artifact_id": artifact_path.stem,
        "status": artifact_status,
        "status_source": "stage_response_artifact_store",
        "artifact_sha256": artifact_sha,
        "response_contract": stored.get("response_contract"),
        "stage": stored.get("stage"),
        "truncated": stored.get("truncated"),
        "provider": stored.get("provider"),
        "model": stored.get("model"),
        "usage": stored.get("usage"),
        "finish_reason": stored.get("finish_reason"),
    }
    return diagnose_v2_intent_document(
        source["concept"], parsed, source_identity=identity, artifact=artifact_metadata
    )


def _revision_path_tokens(pointer: str) -> list[str]:
    if not isinstance(pointer, str) or not pointer.startswith("/"):
        raise LocalIntentRevisionConflict("Revision paths must be absolute JSON pointers.")
    return [token.replace("~1", "/").replace("~0", "~") for token in pointer[1:].split("/")]


def _revision_target(document: Any, tokens: list[str]) -> tuple[Any, str]:
    current = document
    for token in tokens[:-1]:
        if isinstance(current, list):
            if not token.isdigit() or int(token) >= len(current):
                raise LocalIntentRevisionConflict("Revision path points outside the original document.")
            current = current[int(token)]
        elif isinstance(current, dict) and token in current:
            current = current[token]
        else:
            raise LocalIntentRevisionConflict("Revision path does not exist in the original document.")
    return current, tokens[-1]


def _revision_value_at(document: Any, tokens: list[str]) -> Any:
    parent, final = _revision_target(document, tokens)
    if isinstance(parent, list):
        if not final.isdigit() or int(final) >= len(parent):
            raise LocalIntentRevisionConflict("Revision target does not exist in the original document.")
        return parent[int(final)]
    if isinstance(parent, dict) and final in parent:
        return parent[final]
    raise LocalIntentRevisionConflict("Revision target does not exist in the original document.")


def _set_revision_value(document: Any, tokens: list[str], operation: Mapping[str, Any]) -> None:
    parent, final = _revision_target(document, tokens)
    op = operation["op"]
    if isinstance(parent, list):
        if final == "-" and op == "add":
            parent.append(copy.deepcopy(operation["value"]))
            return
        if not final.isdigit() or int(final) >= len(parent):
            raise LocalIntentRevisionConflict("Revision target does not exist in the original document.")
        index = int(final)
        if op == "replace":
            parent[index] = copy.deepcopy(operation["value"])
        elif op == "remove":
            parent.pop(index)
        else:
            raise LocalIntentRevisionConflict("Array insertion is allowed only at an explicit tail path.")
        return
    if not isinstance(parent, dict):
        raise LocalIntentRevisionConflict("Revision target is not an editable object or list.")
    if op == "add" and final not in parent:
        parent[final] = copy.deepcopy(operation["value"])
    elif op == "replace" and final in parent:
        parent[final] = copy.deepcopy(operation["value"])
    elif op == "remove" and final in parent:
        del parent[final]
    else:
        raise LocalIntentRevisionConflict("Revision operation conflicts with the current field.")


def _changed_paths(before: Any, after: Any, prefix: str = "") -> set[str]:
    if isinstance(before, Mapping) and isinstance(after, Mapping):
        changed = set()
        for key in set(before) | set(after):
            escaped = str(key).replace("~", "~0").replace("/", "~1")
            path = f"{prefix}/{escaped}"
            if key not in before or key not in after:
                changed.add(path)
            else:
                changed.update(_changed_paths(before[key], after[key], path))
        return changed
    if isinstance(before, list) and isinstance(after, list):
        changed = set()
        shared = min(len(before), len(after))
        for index in range(shared):
            changed.update(_changed_paths(before[index], after[index], f"{prefix}/{index}"))
        if len(before) != len(after):
            changed.add(f"{prefix}/{shared}")
        return changed
    return set() if before == after else {prefix or "/"}


def apply_manual_v2_revision(
    concept: CombatSkillKitConceptIRV2,
    original_document: Mapping[str, Any],
    revision: Mapping[str, Any],
    *,
    approved_paths: list[str] | tuple[str, ...],
    human_confirmed: bool,
    expected_source_identity: Mapping[str, str],
    base_document: Mapping[str, Any] | None = None,
    base_revision_id: str | None = None,
) -> dict[str, Any]:
    """Apply a fingerprint-bound, human-approved patch and re-run the full gate."""
    if human_confirmed is not True:
        raise LocalIntentRevisionConflict("Explicit human confirmation is required.")
    if not isinstance(revision, Mapping) or revision.get("schema_version") != _LOCAL_REVISION_SCHEMA:
        raise LocalIntentRevisionConflict("The local revision contract version is unsupported.")
    if not isinstance(original_document, Mapping):
        raise LocalIntentRevisionConflict("The original V2 intent must be an object.")
    current_stage_a_sha = _content_sha256(concept.model_dump(mode="json"))
    current_response_sha = _canonical_document_sha256(original_document)
    base = dict(base_document) if base_document is not None else dict(original_document)
    base_candidate_sha = _canonical_document_sha256(base)
    if (
        expected_source_identity.get("stage_a_sha256") != current_stage_a_sha
        or expected_source_identity.get("response_sha256") != current_response_sha
    ):
        raise LocalIntentRevisionConflict("The original Stage A or response fingerprint is stale.")
    identity_keys = set(expected_source_identity)
    if not identity_keys or any(
        revision.get(key) != value for key, value in expected_source_identity.items()
    ):
        raise LocalIntentRevisionConflict("The revision source identity does not match its diagnosis.")
    if revision.get("source_response_sha256") not in (None, current_response_sha):
        raise LocalIntentRevisionConflict("The revision source response fingerprint is stale.")
    if revision.get("source_artifact_sha256") not in (
        None,
        expected_source_identity.get("artifact_sha256"),
    ):
        raise LocalIntentRevisionConflict("The revision source Artifact fingerprint is stale.")
    has_base_binding = "base_revision_id" in revision or "base_candidate_sha256" in revision
    if has_base_binding:
        if (
            revision.get("base_revision_id") != base_revision_id
            or revision.get("base_candidate_sha256") != base_candidate_sha
        ):
            raise LocalIntentRevisionConflict("The revision base version fingerprint is stale.")
    elif base_document is not None or base_revision_id is not None:
        raise LocalIntentRevisionConflict("A prior revision requires an explicit base fingerprint.")
    if base_revision_id is None and base_candidate_sha != current_response_sha:
        raise LocalIntentRevisionConflict("The first revision must start from the immutable source response.")
    allowed_revision_fields = {
        "schema_version",
        "operations",
        *identity_keys,
        "source_response_sha256",
        "source_artifact_sha256",
        "base_revision_id",
        "base_candidate_sha256",
    }
    if set(revision) - allowed_revision_fields:
        raise LocalIntentRevisionConflict("The revision contains unsupported top-level fields.")

    allowed_paths = set(approved_paths)
    operations = revision.get("operations")
    if not isinstance(operations, list) or not operations or len(operations) > 32:
        raise LocalIntentRevisionConflict("A local revision must contain 1 to 32 operations.")

    candidate = copy.deepcopy(base)
    seen_paths: set[str] = set()
    for operation in operations:
        if not isinstance(operation, Mapping):
            raise LocalIntentRevisionConflict("Every revision operation must be an object.")
        op = operation.get("op")
        path = operation.get("path")
        if op not in {"add", "replace", "remove"} or not isinstance(path, str):
            raise LocalIntentRevisionConflict("Only explicit add, replace, and remove operations are supported.")
        if set(operation) - {"op", "path", "expected", "value"}:
            raise LocalIntentRevisionConflict("The revision operation contains unsupported fields.")
        if path.startswith(("/roles", "/feature_bindings")) or re.match(
            r"^/choices/\d+/(?:choice_ref|opportunity_cost_ref)(?:/|$)", path
        ):
            raise LocalIntentRevisionConflict("The requested path contains a frozen Stage A binding.")
        if not _LOCAL_REVISION_PATH.fullmatch(path):
            raise LocalIntentRevisionConflict("The requested path is outside the bounded local revision scope.")
        if path not in allowed_paths:
            raise LocalIntentRevisionConflict(f"The requested path was not approved: {path}")
        if any(
            path == existing or path.startswith(existing + "/") or existing.startswith(path + "/")
            for existing in seen_paths
        ):
            raise LocalIntentRevisionConflict(f"The revision contains conflicting writes near {path}.")
        if op in {"add", "replace"} and "value" not in operation:
            raise LocalIntentRevisionConflict(f"The {op} operation requires a replacement value.")
        if "expected" not in operation:
            raise LocalIntentRevisionConflict("Every operation requires an expected-value precondition.")
        seen_paths.add(path)
        tokens = _revision_path_tokens(path)
        if op == "add":
            if operation["expected"] is not None:
                raise LocalIntentRevisionConflict("Add operations must assert that the target is absent.")
            if path not in {"/effects/-", "/states/-"} and not path.endswith("/steps/-"):
                raise LocalIntentRevisionConflict("Add is supported only for explicitly approved list tails.")
        elif _revision_value_at(candidate, tokens) != operation["expected"]:
            raise LocalIntentRevisionConflict(f"The expected value no longer matches at {path}.")
        _set_revision_value(candidate, tokens, operation)

    changed_paths = _changed_paths(base, candidate)
    for changed_path in changed_paths:
        if not any(
            changed_path == path
            or changed_path.startswith(path.rstrip("/") + "/")
            or (path.endswith("/-") and changed_path.startswith(path[:-2] + "/"))
            for path in seen_paths
        ):
            raise LocalIntentRevisionConflict("The structured diff contains an unapproved field change.")

    diagnosis = diagnose_v2_intent_document(
        concept,
        candidate,
        source_identity=expected_source_identity,
        artifact={"status": "ORIGINAL_ARTIFACT_UNCHANGED"},
    )
    mapping = diagnosis["mapping"]
    b2_eligible = (
        diagnosis["formal_validation"] == "SCHEMA_VALID"
        and mapping is not None
        and mapping.get("status") == "READY_FOR_B2_WITH_GAPS"
    )
    return {
        "revision_schema": _LOCAL_REVISION_SCHEMA,
        "source_identity": dict(expected_source_identity),
        "base_revision_id": base_revision_id,
        "base_candidate_sha256": base_candidate_sha,
        "operations": copy.deepcopy(operations),
        "changed_paths": sorted(changed_paths),
        "schema_valid": diagnosis["formal_validation"] == "SCHEMA_VALID",
        "mapping_status": diagnosis["mapping_status"],
        "mapping": mapping,
        "b2_handoff_eligible": b2_eligible,
        "revised_document": candidate,
        "remaining_issues": diagnosis["issues"],
        "candidate_sha256": _canonical_document_sha256(candidate),
    }


# Human interpretation for the two frozen artifacts. These annotations name
# observable design moments, not repair values for the old Runtime fields.
# None records where the text cannot select a moment.
_MOMENT_ANNOTATIONS = {
    "first": {
        "e_deploy_echo": "projectile_turn",
        "e_gain_echo": "echo_opens",
        "e_card_damage": None,
        "basic_hit": "own_impact",
        "passive_split_read": "crosses_echo",
        "passive_split_damage": "split_impact",
        "passive_spend_echo": "crosses_echo",
        "q_axis_start": "cast",
        "q_axis_reward": "crosses_echo",
        "support_entry": "switch_in",
        "support_split": "projectile_tracks",
        "r_consume_echo": None,
        "r_clear_echo": None,
    },
    "second": {
        "e_foldback_apply": "projectile_turn",
        "e_gain_echo": None,
        "e_base_damage": None,
        "e_pass_echo": "crosses_echo",
        "e_spend_echo": "crosses_echo",
        "e_split_reward": "split_impact",
        "e_split_secondary": "split_impact",
        "support_cluster_entry": "switch_in",
        "support_followup": "projectile_tracks",
        "q_axis_start": "cast",
        "q_first_beat": "first_beat",
        "q_second_beat": "second_beat",
        "wait_cluster_gap": "cluster_ready",
    },
}
_REVERSE_KINDS = {typed: semantic for semantic, typed in _KINDS.items()}
_REVERSE_TIMING = {typed: semantic for semantic, typed in _TIMING.items()}


def _extract_history(label, doc):
    """Keep structured facts and list every hand-labeled interpretation separately."""
    effects = {}
    annotations = []
    original_gaps = {row["gap_id"]: row for row in doc["runtime_gaps"]}
    support = {row["event_id"]: row for row in doc["support_relations"]}
    for index, row in enumerate(doc["events"]):
        event_id = row["event_id"]
        moment = _MOMENT_ANNOTATIONS[label][event_id]
        kind = _REVERSE_KINDS[row["kind"]]
        gap = original_gaps.get(row.get("runtime_gap_id"), {}).get("missing_capability")
        annotation = {
            "field": f"events[{index}].trigger_text",
            "text": row["trigger_text"],
            "when": moment,
        }
        if event_id == "support_split":
            # The prose describes an independent projectile, with no State
            # reaction source. Preserve it as a proposal, and disclose the reading.
            kind = "observe"
            annotation["effect_interpretation"] = (
                "unsupported projectile payoff, not a State reaction"
            )
        if event_id == "support_cluster_entry":
            gap = "The declared switch can open a mark. The requested physical clustering has no mapping."
            annotation["capability_interpretation"] = gap
        alternatives = []
        if label == "second" and event_id == "e_gain_echo":
            alternatives = ["cast", "echo_opens"]
            annotation["unresolved_alternatives"] = alternatives
        annotations.append(annotation)
        relation = support.get(event_id, {})
        effects[event_id] = _Effect(
            slot=row["slot"],
            effect=kind,
            on=(row.get("reference") or {}).get("id"),
            when=moment,
            mode=row.get("mode_name"),
            text=row["trigger_text"],
            recipient=row["target"],
            alternate_moments=alternatives,
            marked_target=row.get("state_operation") == "create_if_marked_target_exists",
            reacting_to=row.get("source_skill_slots", []) if kind == "react" else [],
            gap=gap,
            collaboration=relation.get("related_skill_slot"),
            benefit=relation.get("expected_benefit"),
        )
    choices = []
    for row in doc["decision_branches"]:
        steps = [
            _Step.model_validate(effects[event_id].model_dump(include=set(_Step.model_fields)))
            for event_id in row.get("event_path", ())
        ]
        choices.append(
            _Choice(
                action=row["choice_action"],
                condition=row["operational_path"],
                benefit=row["expected_battle_benefit"],
                risk=None,
                window=row.get("window_state_id"),
                steps=steps,
            )
        )
    intent = MechanismIntent(
        schema_version=COMBAT_SKILLKIT_MECHANISM_INTENT_V1,
        roles={
            slot: {
                "role_in_loop": role["role_in_loop"],
                "duty": role["duty"],
                "cost": role.get("activation_cost_mode"),
                "modes": [
                    {"name": mode["name"], "condition": mode["condition"]}
                    for mode in role.get("mode_constraints", ())
                ],
                "constraints": role.get("constraints", []),
            }
            if role["status"] == "DEFINED"
            else None
            for slot, role in doc["skill_roles"].items()
        },
        effects=list(effects.values()),
        states=[
            _State(
                state_id=state["state_id"],
                name=state["name"],
                purpose=state["purpose"],
                lifetime=state["lifecycle"],
                ends_when=_REVERSE_TIMING.get(state.get("expires_on_intent")),
            )
            for state in doc["states"]
        ],
        choices=choices,
        features=[
            _Feature(
                feature=item["feature_id"],
                slots=item["skill_slots"],
                promise=item["preservation_rule"],
            )
            for item in doc["feature_constraints"]
        ],
    )
    return intent, annotations


def _ledger_count(path, run_id):
    directory = path.parent.parent
    database = (directory / "isolated-stage-b.sqlite3").resolve(strict=True)
    if database.parent != directory:
        raise ValueError("The ledger must be in the isolated artifact directory.")
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        row = db.execute(
            "SELECT audit_json FROM combat_skillkit_generation_runs WHERE run_id=?", (run_id,)
        ).fetchone()
    if row is None:
        raise ValueError("Supplied artifact does not belong to the adjacent isolated ledger.")
    failure = next(
        (
            entry
            for entry in json.loads(row[0])
            if entry.get("phase") == "B1" and entry.get("status") == "FAILED"
        ),
        None,
    )
    if failure is None:
        raise ValueError("The supplied isolated ledger has no B1 failure entry.")
    return len(failure["issues"])


def _history_evidence(doc, wire, rules):
    events = {event["event_id"]: event for event in doc["events"]}
    gaps = {gap["gap_id"]: gap["event_id"] for gap in doc["runtime_gaps"]}
    return {
        "wire_rejected_event_indices": sorted(
            {
                error.path[1]
                for error in wire.iter_errors(doc)
                if len(error.path) > 1 and error.path[0] == "events"
            }
        ),
        "unknown_order_ids": [
            {"edge_index": index, **edge}
            for index, edge in enumerate(doc["event_order"])
            if edge["before_event_id"] not in events or edge["after_event_id"] not in events
        ],
        "invalid_gap_references": [
            event["event_id"]
            for event in events.values()
            if event.get("runtime_gap_id")
            and gaps.get(event["runtime_gap_id"]) != event["event_id"]
        ],
        "unsupported_mapped_moments": [
            {"event": event["event_id"], "timing": event["timing_intent"]}
            for event in events.values()
            if event["timing_intent"] is not None
            and event["kind"] != "reactive_damage"
            and not _allowed_event(event, rules)
        ],
        "duplicate_state_relations": [
            {
                "state": state["state_id"],
                "duplicate_read_consume": sorted(
                    set(state.get("reader_event_ids", ()))
                    & set(state.get("consumer_event_ids", ()))
                ),
            }
            for state in doc["states"]
            if set(state.get("reader_event_ids", ())) & set(state.get("consumer_event_ids", ()))
        ],
        "resource_owners": [
            {
                "resource": path["resource_id"],
                "gain": [events[event_id]["slot"] for event_id in path["producer_event_ids"]],
                "spend": [events[event_id]["slot"] for event_id in path["consumer_event_ids"]],
            }
            for path in doc["resource_paths"]
        ],
    }


def replay(concept, first: Path, second: Path) -> dict:
    """Compare known Flash artifacts in place, without making or resuming a Run."""
    if not _uses_echo_reference_contract(concept):
        raise ValueError("The artifact annotations require the exact frozen Mahiru Stage A.")
    rules = _plan_event_rules(concept)
    schema = _b1_schema(concept, rules)
    validator = Draft202012Validator(schema)
    event_validator = Draft202012Validator(
        {"$defs": schema["$defs"], **schema["properties"]["events"]["items"]}
    )
    reports = []
    for label, supplied in (("first", first), ("second", second)):
        source = supplied.resolve(strict=True)
        if source.parent.name != "artifacts" or source.suffix != ".dpapi":
            raise ValueError("Replay requires a DPAPI Artifact from the isolated run.")
        run_id = _KNOWN_RUNS[label]
        stored = StageResponseArtifactStore(source.parent, WindowsDPAPISecretProtector()).load(
            source.stem, expected_run_id=run_id, preserve_expired=True, allow_expired=True
        )
        doc = json.loads(stored["raw_response"])
        if doc != stored["structured_output"]:
            raise ValueError("The preserved response differs from the recorded structured output.")
        intent, annotations = _extract_history(label, doc)
        result = map_intent(concept, intent)
        reports.append(
            {
                "run_id": run_id,
                "prior_reported_issue_count": _ledger_count(source, run_id),
                "observed_graph": _history_evidence(doc, validator, rules),
                "manual_annotations": annotations,
                "independently_extracted_intent": intent.model_dump(mode="json"),
                "proposed_old_gap_intents": [
                    {key: gap[key] for key in ("design_intent", "missing_capability")}
                    for gap in doc["runtime_gaps"]
                ],
                "mapping": result,
                "new_invalid_mapped_event_count": sum(
                    not event_validator.is_valid(event)
                    for event in result["draft_mapping"]["events"]
                ),
            }
        )
    return {
        "provider_requests": 0,
        "stage_a_sha256": _content_sha256(concept.model_dump(mode="json")),
        "frozen_stage_a_choices": concept.player_decision.model_dump(mode="json"),
        "runs": reports,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("schema", help="print the proposed designer-facing intent schema")
    raw = commands.add_parser("map", help="map a local JSON document with stage_a and intent keys")
    raw.add_argument("case", type=Path)
    diagnose = commands.add_parser(
        "diagnose",
        help="read-only diagnosis of a saved V2 DPAPI response and Stage A snapshot",
    )
    diagnose.add_argument("--snapshot", type=Path, required=True)
    diagnose.add_argument("--artifact", type=Path, required=True)
    diagnose.add_argument("--run-id", required=True)
    revise = commands.add_parser(
        "revise",
        help="apply a human-authored, approved JSON patch in memory and revalidate",
    )
    revise.add_argument("--snapshot", type=Path, required=True)
    revise.add_argument("--artifact", type=Path, required=True)
    revise.add_argument("--run-id", required=True)
    revise.add_argument("--revision", type=Path, required=True)
    revise.add_argument(
        "--approve-path",
        action="append",
        required=True,
        help="exact JSON Pointer path the human approved; may be repeated",
    )
    revise.add_argument(
        "--confirm",
        action="store_true",
        help="explicitly confirm applying the supplied local patch in memory",
    )
    history = commands.add_parser("replay", help="replay the two existing encrypted B1 samples")
    history.add_argument("--snapshot", type=Path, required=True)
    history.add_argument("--first", type=Path, required=True)
    history.add_argument("--second", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.command == "schema":
            result = MechanismIntent.model_json_schema()
        elif args.command == "map":
            document = json.loads(args.case.read_text(encoding="utf-8"))
            result = map_intent(
                CombatSkillKitConceptIRV2.model_validate(document["stage_a"]),
                MechanismIntent.model_validate(document["intent"]),
            )
        elif args.command in {"diagnose", "revise"}:
            report = diagnose_v2_artifact(args.snapshot, args.artifact, args.run_id)
            if args.command == "diagnose":
                result = {key: value for key, value in report.items() if key != "stage_a_concept"}
            else:
                revision = json.loads(args.revision.read_text(encoding="utf-8"))
                result = apply_manual_v2_revision(
                    report["stage_a_concept"],
                    report["original_document"],
                    revision,
                    approved_paths=args.approve_path,
                    human_confirmed=args.confirm,
                    expected_source_identity=report["source_identity"],
                )
        else:
            result = replay(
                read_stage_a_reference(args.snapshot)["concept"], args.first, args.second
            )
    except (
        OSError,
        sqlite3.Error,
        ValidationError,
        ValueError,
        KeyError,
        StageResponseArtifactError,
        LocalIntentRevisionConflict,
    ) as error:
        parser.exit(2, f"Offline prototype input failed ({type(error).__name__}): {error}\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
