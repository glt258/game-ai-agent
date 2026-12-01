"""Deterministic, source-bound amendments to an existing numeric proposal.

These are explicit human review recipes, not generated mechanics or a Runtime.
Accepted rules supplement NumericTargetIR in the existing proposal audit. Their
source snapshots must still match before they can authorize a numeric binding.
"""
from __future__ import annotations

import copy
import hashlib
import json
from typing import Any

from .combat_skillkit_creative_ir import (
    CombatAuthoringDraftV1,
    CombatAuthoringNumericIRV1,
    authoring_skill_mechanic_status,
    numeric_action_target_id,
)


def value_at(payload: dict[str, Any], path: list[Any]) -> Any:
    """Read a bounded path supplied by a server-owned review recipe."""
    for key in path:
        payload = payload[key]
    return payload


def fingerprint(value: Any) -> str:
    """Hash canonical review evidence without embedding its contents in an ID."""
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def decision_rule_sources_match(draft: CombatAuthoringDraftV1, rule: dict[str, Any]) -> bool:
    """Require every source-bound field to still match before activating a rule."""
    sources = rule.get("sources")
    if not isinstance(sources, list) or not sources:
        return False

    payload = draft.model_dump(mode="json")
    for source in sources:
        if not isinstance(source, dict):
            return False
        path = source.get("path")
        expected = source.get("fingerprint")
        if not isinstance(path, list) or not isinstance(expected, str) or not expected:
            return False
        try:
            actual = fingerprint(value_at(payload, path))
        except (KeyError, IndexError, TypeError):
            return False
        if actual != expected:
            return False
    return True


def _effective_decisions(
    draft: CombatAuthoringDraftV1,
    audits: list[Any] | None,
) -> tuple[dict[str, Any], dict[str, str | None]]:
    draft_decisions = copy.deepcopy(draft.approved_mechanic_decisions)
    recovered_decisions: dict[str, Any] = {}
    recovered_attempts: dict[str, str | None] = {}
    for audit in audits or []:
        if not isinstance(audit, dict):
            continue
        audited = audit.get("mechanic_decisions")
        if not isinstance(audited, dict):
            continue
        attempt_id = audit.get("attempt_id")
        for decision_id, decision in audited.items():
            if decision_id not in draft_decisions:
                recovered_decisions[decision_id] = copy.deepcopy(decision)
                recovered_attempts[decision_id] = attempt_id if isinstance(attempt_id, str) else None

    decisions = dict(draft_decisions)
    decisions.update(recovered_decisions)
    return decisions, recovered_attempts


def active_decision_rules(draft: CombatAuthoringDraftV1, audits: list[Any] | None = None) -> list[dict[str, Any]]:
    """Read Draft approvals first, recovering only missing decisions from audit.

    Draft decisions take precedence, including an explicit rejection or stale
    decision. The latest audit snapshot fills only absent keys. A recovered
    rule remains a read-only projection and is usable only while all recorded
    source fingerprints still match the current Draft.
    """
    rules = []
    decisions, recovered_attempts = _effective_decisions(draft, audits)
    for decision_id, decision in decisions.items():
        if not isinstance(decision, dict) or decision.get('status') != 'APPLIED':
            continue
        for rule in decision.get('rules', []):
            if not isinstance(rule, dict) or not decision_rule_sources_match(draft, rule):
                continue
            active_rule = copy.deepcopy(rule)
            recovered_from = recovered_attempts.get(decision_id)
            if recovered_from:
                active_rule["recovered_from_attempt_id"] = recovered_from
            rules.append(active_rule)
    return rules


def decision_target_resolution(
    draft: CombatAuthoringDraftV1,
    audits: list[Any] | None,
    target_id: str,
) -> dict[str, Any]:
    """Return the current decision evidence associated with one numeric target.

    The decision ID is discovered from the saved rules that actually reference
    the target. This keeps diagnostics aligned with authored source metadata
    instead of assigning a particular target to a hard-coded decision.
    """
    decisions, _ = _effective_decisions(draft, audits)
    matches = [
        (decision_id, decision)
        for decision_id, decision in decisions.items()
        if isinstance(decision, dict)
        and any(
            isinstance(rule, dict) and rule.get("target_id") == target_id
            for rule in decision.get("rules", [])
        )
    ]
    if not matches:
        # A current explicit rejection/supersession may intentionally retain no
        # rules. Use prior target evidence only to identify that decision key;
        # its current Draft status remains authoritative.
        historical_ids: list[str] = []
        for audit in audits or []:
            if not isinstance(audit, dict):
                continue
            audited = audit.get("mechanic_decisions")
            if not isinstance(audited, dict):
                continue
            for decision_id, decision in audited.items():
                if not isinstance(decision, dict):
                    continue
                if any(
                    isinstance(rule, dict) and rule.get("target_id") == target_id
                    for rule in decision.get("rules", [])
                ):
                    if isinstance(decision_id, str) and decision_id not in historical_ids:
                        historical_ids.append(decision_id)
        matches = [
            (decision_id, decisions[decision_id])
            for decision_id in historical_ids
            if decision_id in decisions and isinstance(decisions[decision_id], dict)
        ]
    if not matches:
        return {"decision_id": None, "status": "MISSING_DECISION", "rule": None}

    # _effective_decisions preserves the existing Draft-first, latest-audit
    # ordering; use the last matching rule if a target has a reviewed history.
    decision_id, decision = matches[-1]
    if not isinstance(decision, dict):
        return {"decision_id": decision_id, "status": "INVALID_DECISION", "rule": None}
    rules = [
        rule for rule in decision.get("rules", [])
        if isinstance(rule, dict) and rule.get("target_id") == target_id
    ]
    rule = rules[-1] if rules else None

    status = decision.get("status")
    if status == "REJECTED":
        return {"decision_id": decision_id, "status": "REJECTED", "rule": rule}
    if status == "SUPERSEDED":
        return {"decision_id": decision_id, "status": "SUPERSEDED", "rule": rule}
    if status != "APPLIED":
        return {"decision_id": decision_id, "status": "NOT_APPROVED", "rule": rule}
    if not rule:
        return {"decision_id": decision_id, "status": "TARGET_RULE_MISSING", "rule": None}
    if any(decision_rule_sources_match(draft, rule) for rule in rules):
        return {"decision_id": decision_id, "status": "SOURCE_MATCHES_TARGET_UNAVAILABLE", "rule": rule}
    for rule in rules:
        sources = rule.get("sources")
        if not isinstance(sources, list) or not sources:
            return {"decision_id": decision_id, "status": "SOURCE_MISSING", "rule": rule}
        for source in sources:
            if not isinstance(source, dict) or not isinstance(source.get("path"), list):
                return {"decision_id": decision_id, "status": "SOURCE_MISSING", "rule": rule}
            try:
                value_at(draft.model_dump(mode="json"), source["path"])
            except (KeyError, IndexError, TypeError):
                return {"decision_id": decision_id, "status": "SOURCE_MISSING", "rule": rule}
    return {"decision_id": decision_id, "status": "SOURCE_MISMATCH", "rule": rule}


def decision_resolution_status(
    draft: CombatAuthoringDraftV1,
    audits: list[Any] | None,
    target_id: str,
) -> str:
    """Explain why a decision-backed numeric target is not currently available."""
    return str(decision_target_resolution(draft, audits, target_id)["status"])


def reconcile_applied_decisions(draft: CombatAuthoringDraftV1) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Keep only source-matching approved rules after a full mechanism replacement.

    Explicit non-applied decisions remain as tombstones so an older audit cannot
    resurrect a rejected or superseded decision for the same key.
    """
    retained: dict[str, Any] = {}
    invalidated: list[dict[str, Any]] = []
    for decision_id, decision in draft.approved_mechanic_decisions.items():
        if not isinstance(decision, dict) or decision.get("status") != "APPLIED":
            retained[decision_id] = copy.deepcopy(decision)
            continue

        source_rules = decision.get("rules", [])
        if not isinstance(source_rules, list) or not source_rules:
            retained[decision_id] = copy.deepcopy(decision)
            continue

        applicable = [
            copy.deepcopy(rule)
            for rule in source_rules
            if isinstance(rule, dict) and decision_rule_sources_match(draft, rule)
        ]
        stale = [
            rule for rule in source_rules
            if not isinstance(rule, dict) or not decision_rule_sources_match(draft, rule)
        ]
        if applicable:
            retained_decision = copy.deepcopy(decision)
            retained_decision["rules"] = applicable
            retained[decision_id] = retained_decision
        else:
            retained_decision = copy.deepcopy(decision)
            retained_decision["status"] = "SUPERSEDED"
            retained_decision["rules"] = []
            retained[decision_id] = retained_decision

        for rule in stale:
            invalidated.append({
                "decision_id": decision_id,
                "target_id": rule.get("target_id") if isinstance(rule, dict) else None,
                "source_paths": [
                    source.get("path")
                    for source in rule.get("sources", [])
                    if isinstance(source, dict) and isinstance(source.get("path"), list)
                ] if isinstance(rule, dict) else [],
                "reason": "SOURCE_FINGERPRINT_CHANGED_OR_MISSING",
            })
    return retained, invalidated


def _action(draft: CombatAuthoringDraftV1, slot: str, kind: str, hint: str = '') -> int | None:
    skill = draft.skills.get(slot)
    if skill is None or authoring_skill_mechanic_status(skill) != 'CURRENT' or skill.typed_mechanic is None:
        return None
    matches = [
        index for index, action in enumerate(skill.typed_mechanic.actions)
        if action.kind == kind and hint in action.trigger_text
    ]
    return matches[0] if len(matches) == 1 else None


def _typed_target(draft: CombatAuthoringDraftV1, slot: str, index: int, kind: str, hint: str) -> str | None:
    """Resolve a decision recipe to the corresponding persisted main-action ID."""
    skill = draft.skills.get(slot)
    if skill is None or authoring_skill_mechanic_status(skill) != "CURRENT" or skill.typed_mechanic is None:
        return None
    actions = skill.typed_mechanic.actions
    if index >= len(actions):
        return None
    action = actions[index]
    matches_hint = hint in action.trigger_text or getattr(action, "reference_id", None) == hint
    if action.kind != kind or not matches_hint:
        return None
    return numeric_action_target_id(slot, "main", action)


def build_decision_candidates(draft: CombatAuthoringDraftV1, numeric: CombatAuthoringNumericIRV1, stored: dict[str, Any]) -> list[dict[str, Any]]:
    """Prepare the six requested policies from real source objects, without writes.

    Absence or ambiguity hides the recipes rather than inventing skills/resources.
    IDs here identify review recipes, not characters. Character/skill names and
    resource identities always come from the selected saved draft.
    """
    if not {'e', 'q', 'support', 'passive'}.issubset(draft.skills) or draft.numeric is None:
        return []
    resources = (draft.core_concept or {}).get('resources', [])
    if len(resources) != 1:
        return []
    resource = resources[0]
    resource_id, resource_name = resource.get('resource_id'), resource.get('name')
    constellations = {item.id: index for index, item in enumerate(draft.numeric.constellations)}
    if not {'C2', 'C5', 'C6'}.issubset(constellations) or not resource_id:
        return []
    indices = {'e_early': _action(draft, 'e', 'damage', '提前结算'),
               'q_echo': _action(draft, 'q', 'damage', '迟响'),
               'q_cost': _action(draft, 'q', 'resource_spend'),
               'passive_gain': _action(draft, 'passive', 'resource_gain'),
               'support_gain': _action(draft, 'support', 'resource_gain')}
    e_actions = draft.skills['e'].typed_mechanic.actions if draft.skills['e'].typed_mechanic else []
    q_actions = draft.skills['q'].typed_mechanic.actions if draft.skills['q'].typed_mechanic else []
    e_costs = [
        index for index, action in enumerate(e_actions)
        if action.kind in {'state_consume', 'resource_spend'}
        and getattr(action, 'reference_id', None) == resource_id
    ]
    q_base = [
        index for index, action in enumerate(q_actions)
        if action.kind == 'damage' and index != indices['q_echo']
    ]
    if any(index is None for index in indices.values()) or len(e_costs) != 1 or len(q_base) != 1:
        return []
    indices.update(e_cost=e_costs[0], q_base=q_base[0])

    typed_target_ids = {
        "passive_gain": _typed_target(draft, "passive", indices["passive_gain"], "resource_gain", "获得1层"),
        "support_gain": _typed_target(draft, "support", indices["support_gain"], "resource_gain", "获得2层"),
        "e_early": _typed_target(draft, "e", indices["e_early"], "damage", "提前结算"),
        "e_cost": _typed_target(draft, "e", indices["e_cost"], "resource_spend", resource_id),
        "q_base": _typed_target(draft, "q", indices["q_base"], "damage", "基础倍率"),
        "q_echo": _typed_target(draft, "q", indices["q_echo"], "damage", "迟响"),
        "q_cost": _typed_target(draft, "q", indices["q_cost"], "resource_spend", resource_id),
    }
    if any(value is None for value in typed_target_ids.values()):
        return []

    def parameter(owner: str, words: tuple[str, ...], *, exclude: tuple[str, ...] = ()) -> Any:
        choices = [entry for entry in numeric.values if entry.authoring_id.startswith(owner + '_')
                   and any(word in entry.label for word in words) and not any(word in entry.label for word in exclude)]
        return choices[0] if len(choices) == 1 else None

    params = {
        'e_early': parameter('e', ('提前结算',)), 'q_layer': parameter('q', ('每层',)),
        'q_base': parameter('q', ('基础倍率',), exclude=('迟响',)), 'q_echo': parameter('q', ('迟响基础倍率',)),
        'q_cost': parameter('q', ('消耗',)), 'q_window': parameter('q', ('窗口',)),
        'passive_gain': parameter('passive', ('获取', '获得')), 'support_gain': parameter('support', ('获取', '获得')),
        'c2_hit': parameter('c2', ('倍率', '伤害')), 'c5_layer': parameter('c5', ('每层',)),
        'c6_hit': parameter('c6', ('追加伤害',)), 'c6_end': parameter('c6', ('结束伤害',)),
    }
    if any(entry is None for entry in params.values()):
        return []
    payload = draft.model_dump(mode='json')
    candidates = []

    def field(path: list[Any], label: str, after: Any, *, editable: bool = False, invariant: str = '') -> dict[str, Any]:
        return {'key': '.'.join(map(str, path)), 'path': path, 'label': label,
                'before': copy.deepcopy(value_at(payload, path)), 'after': after, 'editable': editable, 'invariant': invariant}

    def action_field(slot: str, index: int, after: str) -> dict[str, Any]:
        return field(['skills', slot, 'actions', index], f'{draft.skills[slot].name} · 机制动作', after)

    def description(slot: str, sentence: str) -> dict[str, Any]:
        return field(['skills', slot, 'description'], draft.skills[slot].name, draft.skills[slot].description + '\n' + sentence, editable=True, invariant=sentence)

    def rule(kind: str, sources: list[list[Any]], **values: Any) -> dict[str, Any]:
        return {'kind': kind, 'source_paths': sources, **values}

    def add(identifier: str, title: str, fields: list[dict[str, Any]], rules: list[dict[str, Any]], param_roles: list[str], impact: str) -> None:
        previous = stored.get(identifier)
        if previous and previous.get('status') in {'APPLIED', 'REJECTED'}:
            candidates.append(copy.deepcopy(previous))
            return
        edits = (previous or {}).get('edits', {})
        conflict = False
        for item in fields:
            edit = edits.get(item['key'])
            if edit:
                conflict |= edit['base'] != item['before']
                item['after'] = edit['text']
        data = {'id': identifier, 'title': title, 'status': 'PENDING', 'fields': fields, 'rules': rules,
                'impact': impact, 'preserved_numbers': [params[role].model_dump(mode='json') for role in param_roles],
                'local_review': '仅重验受影响参数的单位、引用与等级来源，不重新生成数值。', 'conflict': conflict,
                'edits': copy.deepcopy(edits)}
        candidates.append(data)

    support_index, passive_index = indices['support_gain'], indices['passive_gain']
    allowed = list(resource.get('gained_by_slots', []))
    if 'support' not in allowed:
        allowed.append('support')
    sentence = f'支援切换入场时直接获得2层「{resource_name}」，不扩大到其他产层场景。'
    passive_sentence = '被动的额外1层仅由窗口结束后的下一次普通攻击或E命中兑现一次，不是被动独立、无条件地产层。'
    add('1A', '保留 Support 入场产层与被动条件加成', [
        field(['core_concept', 'resources', 0, 'gained_by_slots'], 'Stage A · 允许的产层来源', allowed),
        description('support', sentence),
        description('passive', passive_sentence),
    ], [rule('conditional_resource_gain', [['skills', 'passive', 'actions', passive_index]],
             target_id=typed_target_ids['passive_gain'], parameter_id=params['passive_gain'].authoring_id,
             resource_id=resource_id, source_slots=['basic_attack', 'e'], amount='1'),
        rule('authorized_support_entry', [['core_concept', 'resources', 0, 'gained_by_slots'], ['skills', 'support', 'actions', support_index]],
             target_id=typed_target_ids['support_gain'], parameter_id=params['support_gain'].authoring_id, resource_id=resource_id)],
        ['support_gain', 'passive_gain'], '不增加容量或常驻产层；保留支援切入与 C4 的原有效果。Stage A 只新增规定的 Support 产层授权。')

    e_early, e_cost, q_main, q_cost = indices['e_early'], indices['e_cost'], indices['q_base'], indices['q_cost']
    e_sentence = '提前结算伤害倍率＝本次实际消耗层数×E每层攻击力倍率；无独立结算基础倍率。基础规则消耗全部现有层数；C1生效时按其至多3层规则消费，保留未消费层数。'
    q_sentence = 'Q本体伤害倍率＝Q基础攻击力倍率＋释放时实际消耗层数×Q每层攻击力倍率；消耗全部现有层数，5仅是容量上限，不是固定消耗。'
    e_path, q_path = ['skills', 'e', 'actions', e_early], ['skills', 'q', 'actions', q_main]
    add('2A', '明确 E/Q 的线性采样结算', [description('e', e_sentence), description('q', q_sentence),
        action_field('e', e_early, f'damage · 提前结算{resource_name} · selected_enemy · percent_atk · 实际消耗层数×E每层攻击力倍率'),
        action_field('e', e_cost, f'resource_spend · 提前结算{resource_name} · self · {resource_id} · 按本次结算规则消耗，C1至多3层，否则消耗全部'),
        action_field('q', q_main, 'damage · 释放Q · all_enemies · percent_atk · Q基础倍率＋实际消耗层数×Q每层倍率'),
        action_field('q', q_cost, f'resource_spend · 释放Q · self · {resource_id} · 消耗全部现有{resource_name}'),
    ], [rule('linear_per_resource', [e_path, ['skills', 'e', 'actions', e_cost]],
             target_id=f"{typed_target_ids['e_early']}_per_resource", cost_target_id=typed_target_ids['e_cost'], field_path=f'skills.e.actions.{e_early}', parameter_id=params['e_early'].authoring_id, skill_slot='e', resource_id=resource_id, per_resource=True),
        rule('linear_per_resource', [q_path, ['skills', 'q', 'actions', q_cost]],
             target_id=f"{typed_target_ids['q_base']}_per_resource", cost_target_id=typed_target_ids['q_cost'], field_path=f'skills.q.actions.{q_main}', parameter_id=params['q_layer'].authoring_id, skill_slot='q', resource_id=resource_id, per_resource=True),
        rule('not_applicable_fixed_cost', [['skills', 'q', 'actions', q_cost]], target_id=typed_target_ids['q_cost'], parameter_id=params['q_cost'].authoring_id, reason='Q 消耗全部现有采样；固定5层不是有效消耗参数。')],
        ['e_early', 'q_base', 'q_layer', 'q_cost'], '消费前记录层数，返还不参与本次伤害；纠正 E 的 Resource/State 表达。E每层系数只更正单位，保留原数字。旧 Q 固定消耗条目保留审计并标记不适用。')

    for identifier, cid, sentence, roles, title, policy in [
        ('3A', 'C5', '每层实际消耗的采样，仅为Q本体额外增加一份C5每层攻击力倍率；不影响迟响、R或C6伤害。按Q有效技能等级成长，返还不计入本次消耗层数。', ['c5_layer'], 'C5 只线性强化 Q 本体', 'additive_q_body'),
        ('5A', 'C2', '第二张纸牌使用独立攻击力倍率，按E有效技能等级成长；C3提高E等级时同样生效。不改变输入窗口、产层数量或触发间隔，也不触发提前结算。', ['c2_hit'], 'C2 独立倍率随 E 成长', 'independent_damage'),
        ('6A', 'C6', '两种效果分别使用独立攻击力倍率，均按施放Q时的有效Q技能等级成长；触发攻击的等级不替换该等级。C3提高Q等级时同样生效；持续与触发间隔不变。', ['c6_hit', 'c6_end'], 'C6 两条独立曲线随 Q 成长', 'independent_damage'),
    ]:
        index = constellations[cid]
        path = ['numeric', 'constellations', index, 'effect']
        original = draft.numeric.constellations[index].effect
        rules = []
        for role in roles:
            rules.append(rule(policy, [path], target_id=f'constellation_{cid.lower()}_{role.split("_", 1)[1]}',
                              field_path=f'numeric.constellations.{cid}.effect', constellation_id=cid,
                              parameter_id=params[role].authoring_id, skill_slot='e' if cid == 'C2' else 'q',
                              per_resource=cid == 'C5', semantic_role='damage_on_expiry' if role.endswith('_end') else 'damage_on_hit',
                              numeric_semantics={'damage_basis': 'percent_atk', 'growth_skill_slot': 'e' if cid == 'C2' else 'q',
                                  'level_timing': 'at_q_cast' if cid == 'C6' else 'at_skill_execution',
                                  'applies_to': 'q_body_only' if cid == 'C5' else role}))
        add(identifier, title, [field(path, f'{cid} · {draft.numeric.constellations[index].name}', original + '\n' + sentence, editable=True, invariant=sentence)], rules, roles,
            '保留名称、固定数量、触发条件及原成长曲线；只明确本项公式和等级来源，其他命座不变。')

    echo = indices['q_echo']
    window_sentence = '在采样窗口内释放Q时，迟响倍率乘以1.30；这是相对提高30%，不是增加30个百分点攻击力倍率；只影响迟响。'
    add('4A', '窗口内迟响采用相对乘算', [description('q', window_sentence),
        action_field('q', echo, 'damage · 满序列释放Q · all_enemies · percent_atk · 独立迟响；窗口内倍率×1.30')],
        [rule('window_multiplier', [['skills', 'q', 'actions', echo]], target_id=f"{typed_target_ids['q_echo']}_window_bonus",
              field_path=f'skills.q.actions.{echo}', parameter_id=params['q_window'].authoring_id, skill_slot='q', fixed_value='30')],
        ['q_window', 'q_echo'], '不扩大到 Q 本体、R 或 C6；保留原30%的数值与迟响曲线。30%为固定加成，去掉其冗余等级锚点，不生成新成长。')
    for candidate in candidates:
        if candidate['status'] != 'PENDING':
            continue  # Accepted/rejected snapshots retain their original policy version.
        for approved_rule in candidate['rules']:
            if approved_rule['kind'] == 'linear_per_resource':
                approved_rule['numeric_semantics'] = {'formula': 'n*k' if approved_rule['skill_slot'] == 'e' else 'base+n*k',
                                                      'n': 'actual_spent_before_refund', 'resource_id': resource_id}
            elif approved_rule['kind'] == 'window_multiplier':
                approved_rule['numeric_semantics'] = {'formula': 'base*(1+p/100)', 'applies_to': 'q_late_echo_only'}
        if candidate['status'] == 'PENDING':
            candidate['source_fingerprint'] = fingerprint({
                'fields': [(item['path'], item['before'], item['after']) for item in candidate['fields']],
                'parameters': candidate['preserved_numbers'], 'rules': candidate['rules'],
                'rule_sources': [(path, value_at(payload, path)) for approved_rule in candidate['rules'] for path in approved_rule['source_paths']],
            })
    return sorted(candidates, key=lambda item: item['id'])


def apply_decision(draft: CombatAuthoringDraftV1, candidate: dict[str, Any]) -> CombatAuthoringDraftV1:
    """Apply exactly the reviewed field patch to a copy; names/numbers stay untouched."""
    payload = draft.model_dump(mode='json')
    for item in candidate['fields']:
        if value_at(payload, item['path']) != item['before']:
            raise ValueError('decision source changed')
        if item.get('editable') and item.get('invariant') not in item['after']:
            raise ValueError('the approved policy must remain explicit')
        parent = value_at(payload, item['path'][:-1])
        parent[item['path'][-1]] = copy.deepcopy(item['after'])
    return CombatAuthoringDraftV1.model_validate(payload)


def revise_decision(candidate: dict[str, Any], edits: dict[str, Any]) -> dict[str, Any]:
    """Change readable wording while preserving the explicitly selected policy."""
    result = copy.deepcopy(candidate)
    allowed = {item['key']: item for item in result['fields'] if item.get('editable')}
    if set(edits) - set(allowed):
        raise ValueError('只可修改展示的机制描述，不能修改名称、数值或内部规则。')
    result['edits'] = copy.deepcopy(candidate.get('edits', {}))
    for key, text in edits.items():
        if not isinstance(text, str) or len(text) > 5000 or allowed[key]['invariant'] not in text:
            raise ValueError('请保留这项方案明确的公式与触发规则；可调整其余描述措辞。')
        result['edits'][key] = {'base': allowed[key]['before'], 'text': text}
        allowed[key]['after'] = text
    return result


def bind_accepted_sources(draft: CombatAuthoringDraftV1, candidate: dict[str, Any]) -> list[dict[str, Any]]:
    """Capture new source evidence; old numeric fingerprints are not reused as proof."""
    payload = draft.model_dump(mode='json')
    return [{**rule, 'sources': [{'path': path, 'fingerprint': fingerprint(value_at(payload, path))} for path in rule['source_paths']]}
            for rule in candidate['rules']]
