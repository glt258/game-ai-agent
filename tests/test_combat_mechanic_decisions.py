"""Review explicit design decisions against retained numbers, never a model rewrite."""
import copy
import json
import os
from decimal import Decimal
from pathlib import Path

import pytest
from combat_typed_fixtures import bound_draft, typed_damage, typed_skill
from fastapi.testclient import TestClient
from test_combat_authoring_names import _authoring_response, _start_authoring, _url
from test_combat_designer_staged_generation import FakeProvider, _service
from test_combat_skillkit_compact_generation import _concept_v2

from character_intelligence.combat_mechanic_decisions import (
    apply_decision,
    bind_accepted_sources,
    build_decision_candidates,
)
from character_intelligence.combat_numeric_references import build_authoring_numeric_catalog
from character_intelligence.combat_skillkit_creative_ir import (
    CombatAuthoringNumericIRV1,
    bind_authoring_skill_mechanic,
    expand_authoring_numeric_curve,
    numeric_action_target_id,
)
from combat_semantics.mechanic_ir import MechanicProgramProposalV1
from persistence import PersistenceUnitOfWork
from web.app import create_app


def decision_fixture():
    """Use typed synthetic actions plus explicit review gaps, never prose parsing."""
    resource = {
        "resource_id": "notes", "name": "记录", "purpose": "合成资源。",
        "gained_by_slots": ["basic_attack", "e"], "spent_by_slots": ["e", "q"],
        "accumulates": True,
    }
    typed_skills = {
        "basic_attack": typed_skill("basic_attack", [typed_damage("第一段")]),
        "e": typed_skill("e", [
            typed_damage("释放E"),
            {"kind": "resource_gain", "machine_event": "direct_hit", "trigger_text": "命中获得2层记录", "target": "self", "reference_id": "notes"},
            typed_damage("提前结算每层记录提升伤害"),
            {"kind": "resource_spend", "machine_event": "direct_hit", "trigger_text": "提前结算消耗全部记录", "target": "self", "reference_id": "notes"},
        ]),
        "q": typed_skill("q", [
            typed_damage("基础倍率"),
            {"kind": "resource_spend", "machine_event": "on_use", "trigger_text": "释放Q消耗全部记录", "target": "self", "reference_id": "notes"},
            typed_damage("满层迟响基础倍率，窗口内倍率提高"),
        ]),
        "passive": typed_skill("passive", [
            {"kind": "resource_gain", "machine_event": "direct_hit", "trigger_text": "窗口结束后的下一次普攻或E命中额外获得1层记录", "target": "self", "reference_id": "notes"},
        ]),
        "support": typed_skill("support", [
            {"kind": "resource_gain", "machine_event": "legal_support_switch", "trigger_text": "入场直接获得2层记录", "target": "self", "reference_id": "notes"},
        ]),
    }
    state = {"state_id": "afterglow_window", "name": "余音窗口", "purpose": "定时触发条件。", "lifecycle": "timed"}
    training_parameters = [
        {"parameter_id": f"training_hit_{index + 2}", "unit": "percent_atk",
         "purpose": f"合成普攻训练命中{index + 2}", "growth_scaled": True, "skill_slot": "basic_attack"}
        for index in range(21)
    ]
    training_operations = [
        {"operation_id": f"emit_training_{index + 2}", "operation": "emit_effect",
         "effect": {"effect_id": f"training_effect_{index + 2}", "effect_type": "damage",
                    "target": "target", "amount_parameter_id": f"training_hit_{index + 2}",
                    "unit": "percent_atk"}}
        for index in range(21)
    ]
    training_rules = []
    for rule_index, start in enumerate(range(0, len(training_operations), 7)):
        training_rules.append({
            "rule_id": f"training_rule_{rule_index + 1}", "event_type": "direct_hit",
            "operations": training_operations[start:start + 7], "actor_scope": "owner",
            "priority": 0, "dedupe_scope": "event", "max_triggers": 1,
        })
    program = MechanicProgramProposalV1.model_validate({
        "schema_version": "generic_mechanic_proposal_v1", "states": [],
        "parameters": training_parameters, "rules": training_rules,
    })
    draft = bound_draft(
        resources=[resource], skills=typed_skills, states=[state], mechanic_program=program,
        run_id="synthetic_decision_fixture",
    )
    readable = {
        "basic_attack": {"name": "四连击", "description": "普攻。"},
        "e": {"name": "重听", "description": "命中获得2层记录。提前结算消耗全部记录，每层提升伤害。"},
        "q": {"name": "谢幕", "description": "消耗全部记录，每层提高伤害；满层追加迟响；窗口内迟响倍率提高。"},
        "passive": {"name": "余音", "description": "窗口结束后的下一次普攻或E命中额外获得1层记录。"},
        "support": {"name": "入席", "description": "入场直接获得2层记录。"},
    }
    for slot, value in readable.items():
        skill = draft.skills[slot].model_copy(update=value)
        draft.skills[slot] = bind_authoring_skill_mechanic(skill, typed_skills[slot])
    from character_intelligence.combat_skillkit_creative_ir import bind_authoring_mechanic_program
    draft = bind_authoring_mechanic_program(draft, program)
    draft.r_status = "NO_SKILL"
    draft.numeric = CombatAuthoringNumericIRV1(constellations=[
        {"id": "C1", "name": "一", "effect": "第四段额外获得1层；E至多消耗3层。"},
        {"id": "C2", "name": "二", "effect": "2秒内再按E，造成一次伤害并获得1层；每4秒触发一次。"},
        {"id": "C3", "name": "三", "effect": "由现有规则管理。", "progression_modifiers": {"skill_level_bonus": 3, "skill_slots": ["basic_attack", "e", "q"]}},
        {"id": "C4", "name": "四", "effect": "光环持续时间延长2秒。"},
        {"id": "C5", "name": "五", "effect": "每层使Q伤害额外提升；满层结算后返还2层。"},
        {"id": "C6", "name": "六", "effect": "残响持续6秒，命中追加一次伤害，每2秒触发一次；结束时造成一次伤害。"},
    ])

    def action_target(slot: str, kind: str, hint: str, exclude: str = "") -> str:
        skill = draft.skills[slot].typed_mechanic
        choices = [
            action for action in skill.actions
            if action.kind == kind and hint in action.trigger_text and (not exclude or exclude not in action.trigger_text)
        ]
        assert len(choices) == 1, (slot, kind, hint, choices)
        return numeric_action_target_id(slot, "main", choices[0])

    values = []
    for identifier, label, value, unit, target in [
        ("e_early", "E提前结算每层倍率", "32", "%ATK", action_target("e", "damage", "提前结算")),
        ("q_base", "Q基础倍率", "180", "%ATK", action_target("q", "damage", "基础倍率", "迟响")),
        ("q_layer", "Q每层伤害提升", "24", "%ATK/层", None),
        ("q_cost", "Q记录消耗", "5", "resource_units", action_target("q", "resource_spend", "释放Q")),
        ("q_echo", "Q迟响基础倍率", "96", "%ATK", action_target("q", "damage", "迟响")),
        ("q_window", "Q窗口内倍率加成", "30", "%", None),
        ("passive_gain", "被动额外获取", "1", "resource_units", action_target("passive", "resource_gain", "获得1层")),
        ("support_gain", "Support入场获取", "2", "resource_units", action_target("support", "resource_gain", "获得2层")),
        ("c2_hit", "二命追加倍率", "56", "%ATK", None),
        ("c5_layer", "五命每层额外提升", "12", "%ATK/层", None),
        ("c6_hit", "六命追加伤害", "80", "%ATK", None),
        ("c6_end", "六命结束伤害", "120", "%ATK", None),
    ]:
        values.append({"authoring_id": identifier, "label": label, "value": value, "unit": unit, "target_id": target})
    for index, parameter in enumerate(training_parameters):
        value = str(10 + index)
        values.append({
            "authoring_id": parameter["parameter_id"], "label": parameter["purpose"], "value": value,
            "unit": "%ATK", "target_id": f"mechanic_{parameter['parameter_id']}",
            "level_12": str(Decimal(value) * Decimal("2.1")),
            "level_15": str(Decimal(value) * Decimal("2.4")),
        })
    for entry in values:
        if entry["unit"] == "%ATK" and "level_12" not in entry:
            entry["level_12"] = str(Decimal(entry["value"]) * Decimal("2.1"))
            entry["level_15"] = str(Decimal(entry["value"]) * Decimal("2.4"))
    numeric = CombatAuthoringNumericIRV1(values=values, constellations=draft.numeric.constellations)
    draft.numeric = numeric
    return draft, numeric

def test_six_candidates_are_read_only_scoped_and_bind_existing_values():
    draft, numeric = decision_fixture()
    original = draft.model_dump()
    candidates = build_decision_candidates(draft, numeric, {})
    assert [item['id'] for item in candidates] == ['1A', '2A', '3A', '4A', '5A', '6A']
    assert all(item['status'] == 'PENDING' for item in candidates)
    assert all(item['fields'] and item['rules'] for item in candidates)
    assert draft.model_dump() == original
    assert all(item['preserved_numbers'] for item in candidates)


def test_acceptance_changes_only_selected_mechanisms_and_preserves_names():
    draft, numeric = decision_fixture()
    before = draft.model_dump()
    candidate = build_decision_candidates(draft, numeric, {})[0]
    changed = apply_decision(draft, candidate)
    assert draft.model_dump() == before
    assert changed.core_concept['resources'][0]['gained_by_slots'] == ['basic_attack', 'e', 'support']
    assert changed.skills['q'] == draft.skills['q']
    assert changed.numeric == draft.numeric
    assert all(changed.skills[slot].name == skill.name for slot, skill in draft.skills.items())
    second = build_decision_candidates(changed, numeric, {})[1]
    changed = apply_decision(changed, second)
    assert any(action.startswith('resource_spend') for action in changed.skills['e'].actions)
    assert '消耗全部' in changed.skills['q'].actions[1]
    assert changed.numeric.constellations[2] == draft.numeric.constellations[2]


def test_decision_source_detects_user_edits_and_does_not_reapply_old_rules():
    draft, numeric = decision_fixture()
    candidate = build_decision_candidates(draft, numeric, {})[1]
    altered = copy.deepcopy(draft)
    altered.skills['e'].actions[2] += ' 已手动修改'
    import pytest
    with pytest.raises(ValueError, match='changed'):
        apply_decision(altered, candidate)


def test_accepted_rules_cannot_validate_a_later_changed_source_with_an_old_fingerprint():
    draft, numeric = decision_fixture()
    candidate = build_decision_candidates(draft, numeric, {})[1]
    changed = apply_decision(draft, candidate)
    audits = [{'mechanic_decisions': {'2A': {'status': 'APPLIED', 'rules': bind_accepted_sources(changed, candidate)}}}]
    entry = numeric.values[0].model_copy(update={
        'unit': '%ATK/层', 'target_id': candidate['rules'][0]['target_id'], 'target_fingerprint': None,
    })
    bound, errors = build_authoring_numeric_catalog(changed, audits).resolve(CombatAuthoringNumericIRV1(values=[entry]))
    assert not errors
    old_fingerprint = bound.values[0].target_fingerprint
    changed.skills['e'].actions[2] += ' 消耗规则被另外修改'
    _, errors = build_authoring_numeric_catalog(changed, audits).resolve(bound)
    assert errors
    assert bound.values[0].target_fingerprint == old_fingerprint


def test_history_snapshots_are_not_rewritten_by_current_recipe_definitions():
    draft, numeric = decision_fixture()
    historical = copy.deepcopy(build_decision_candidates(draft, numeric, {})[1])
    historical['status'] = 'APPLIED'
    historical['rules'][0]['numeric_semantics'] = {'formula': 'historical_reviewed_policy'}
    restored = next(item for item in build_decision_candidates(draft, numeric, {'2A': historical}) if item['id'] == '2A')
    assert restored == historical


def seeded_decision_service(tmp_path):
    """Build a 33-entry audit from synthetic mechanisms, never a private replay.

    Twelve values exercise the six decision recipes. Twenty-one independent
    Basic Attack consumers protect retention of unrelated values in that audit.
    The incomplete timed state deliberately keeps final validation strict.
    """
    from test_combat_numeric_generation_browser import _numeric_proposal_with_basis

    source, numeric = decision_fixture()
    # Explicit, complete curves make preservation (including C2/C6) testable.
    for entry in numeric.values:
        if entry.unit == '%ATK':
            entry.level_12 = entry.value * Decimal('2.1')
            entry.level_15 = entry.value * Decimal('2.4')
    numeric = expand_authoring_numeric_curve(numeric, None)
    fixture = {'draft': source.model_dump(mode='json'), 'numeric': numeric.model_dump(mode='json'), 'accepted_audits': []}
    provider = FakeProvider([
        (json.dumps(_concept_v2().model_dump(mode='json')), 'stop'),
        (json.dumps(_authoring_response()), 'stop'),
        (json.dumps(_numeric_proposal_with_basis(fixture['numeric'])), 'stop'),
    ])
    service, _ = _service(tmp_path, provider)
    client = TestClient(create_app(database_path=service.database_path, combat_designer_service=service))
    client.__enter__()
    run_id = _start_authoring(client)
    current = client.get(_url(run_id)).json()
    draft = copy.deepcopy(fixture['draft'])
    draft['run_id'] = run_id
    draft['source_artifact_id'] = current['draft']['source_artifact_id']
    with PersistenceUnitOfWork(service.database_path) as unit:
        run = unit.combat_skillkit_generation_runs.get(run_id)
        stored = unit.combat_skillkit_drafts.get(current['draft_id'])
        unit.combat_skillkit_drafts.update(
            stored.draft_id,
            stored.revision,
            payload=draft,
            source_fingerprint=stored.source_fingerprint,
        )
        # This suite reviews an already-persisted, incomplete numeric proposal.
        # Seed that durable review artifact directly: the current strict catalog
        # correctly blocks new generation until its typed timing gaps are fixed.
        failed_numeric_audit = {
            'stage': 'authoring_numeric',
            'proposal_scope': 'numbers',
            'attempt_id': 'synthetic_failed_numeric_proposal',
            'attempt_kind': 'USER_NUMERIC_PROPOSAL',
            'attempt_state': 'COMPLETED',
            'provider_call_status': 'COMPLETED',
            'outcome': 'FAILED',
            'expected_revision': stored.revision + 1,
            'numeric_validation_passed': False,
            'proposal_payload': fixture['numeric'],
            'numeric_original_payload': fixture['numeric'],
            'mechanic_decisions': {},
            'proposal_design_basis': None,
        }
        unit.combat_skillkit_generation_runs.update(
            run_id,
            expected_revision=run.revision,
            core_proposal=draft['core_concept'],
            audits=[*run.audits, *fixture['accepted_audits'], failed_numeric_audit],
        )
    return service, provider, client, run_id, fixture


def test_decisions_apply_independently_revalidate_free_and_preserve_the_33_entry_audit(tmp_path):
    service, provider, client, run_id, fixture = seeded_decision_service(tmp_path)
    try:
        before = client.get(_url(run_id)).json()
        run_url = f'/api/combat-designer/ai/generation-runs/{run_id}'
        first = client.get(run_url).json()['authoring_numeric_proposal']
        assert len(first['mechanic_decisions']) == 6
        assert all(item['status'] == 'PENDING' for item in first['mechanic_decisions'])
        resource_conflict = next(
            issue for issue in first['validation_issues']
            if issue.get('parameter_label') == '被动额外获取'
        )
        assert '被动设计了获取「记录」' in resource_conflict['message']
        assert client.get(_url(run_id)).json()['draft'] == before['draft']
        for identifier in ('1A', '2A', '3A', '4A', '5A', '6A'):
            current = client.get(_url(run_id)).json()
            review = client.get(run_url).json()['authoring_numeric_proposal']
            candidate = next((item for item in review['mechanic_decisions'] if item['id'] == identifier), None)
            assert candidate is not None, (identifier, review['status'], review['mechanic_decisions'])
            endpoint = _url(run_id)+f"/numeric-proposals/{review['attempt_id']}/decisions/{identifier}"
            response = client.post(endpoint, json={'action': 'APPLY', 'expected_revision': current['revision'], 'source_fingerprint': candidate['source_fingerprint']})
            assert response.status_code == 200, response.text
            assert response.json()['draft']['revision'] == current['revision'] + 1
            duplicate = client.post(endpoint, json={'action': 'APPLY', 'expected_revision': current['revision'], 'source_fingerprint': candidate['source_fingerprint']})
            assert duplicate.status_code == 200 and duplicate.json()['idempotent'] is True
        final = client.get(_url(run_id)).json()
        review = client.get(run_url).json()['authoring_numeric_proposal']
        assert all(item['status'] == 'APPLIED' for item in review['mechanic_decisions'])
        assert len(review['numeric']['values']) == 33
        assert review['numeric_entry_dispositions']['q_cost']['status'] == 'NOT_APPLICABLE'
        assert final['draft']['core_concept']['resources'][0]['gained_by_slots'] == ['basic_attack', 'e', 'support']
        assert all(final['draft']['skills'][slot]['name'] == item['name'] for slot, item in before['draft']['skills'].items())
        assert final['draft']['skills'].get('r') == before['draft']['skills'].get('r')
        assert final['draft']['r_status'] == before['draft']['r_status'] == 'NO_SKILL'
        assert final['draft']['numeric']['values'] == before['draft']['numeric']['values']
        assert final['draft']['numeric']['constellations'][2] == before['draft']['numeric']['constellations'][2]
        for original, retained in zip(fixture['numeric']['values'], review['numeric']['values']):
            assert original['value'] == retained['value']
            if original['authoring_id'].startswith(('c2_', 'c6_')):
                assert original['level_values'] == retained['level_values']
        assert review['status'] == 'VALIDATION_FAILED'  # Timed definitions remain genuinely incomplete.
        assert any(issue['rule_code'] == 'NUMERIC_STATE_DURATION_REQUIRED'
                   for issue in review['validation_issues'])
        assert not any(issue.get('authoring_id') for issue in review['validation_issues']), review['validation_issues']
        targets = {target['key']: target for target in final['numeric_target_catalog']['targets']}
        assert targets['constellation_c2_hit']['growth_skill_slot'] == 'e'
        assert targets['constellation_c6_hit']['growth_skill_slot'] == 'q'
        assert targets['constellation_c6_hit']['numeric_semantics']['level_timing'] == 'at_q_cast'
        assert targets['constellation_c6_end']['growth_skill_slot'] == 'q'
        assert targets['constellation_c5_layer']['approved_formula'] == 'additive_q_body'
        assert targets['constellation_c5_layer']['unit'] == 'percent_atk_per_resource'
        assert targets['constellation_c5_layer']['numeric_semantics']['applies_to'] == 'q_body_only'
        assert not any(issue.get('authoring_id') in {'q_layer', 'c2_hit', 'c5_layer', 'c6_hit', 'c6_end', 'q_cost'} for issue in review['validation_issues'])
        # Only Stage A and Stage B are generated. Numeric generation is not
        # invoked because this test exercises review of a persisted proposal.
        assert len(provider.requests) == 2
        with PersistenceUnitOfWork(service.database_path) as unit:
            run = unit.combat_skillkit_generation_runs.get(run_id)
            audit = next(item for item in run.audits if item.get('attempt_id') == first['attempt_id'])
            assert len(audit['numeric_original_payload']['values']) == 33
            assert run.core_proposal['resources'][0]['gained_by_slots'] == ['basic_attack', 'e', 'support']
    finally:
        client.__exit__(None, None, None)


def test_manual_wording_rejection_and_conflicts_do_not_accept_other_policies(tmp_path):
    service, provider, client, run_id, _ = seeded_decision_service(tmp_path)
    try:
        run_url = f'/api/combat-designer/ai/generation-runs/{run_id}'
        before = client.get(_url(run_id)).json()
        review = client.get(run_url).json()['authoring_numeric_proposal']
        endpoint = _url(run_id)+f"/numeric-proposals/{review['attempt_id']}/decisions/1A"
        candidate = review['mechanic_decisions'][0]
        editable = next(field for field in candidate['fields'] if field['editable'])
        text = editable['after'] + '\n手动补充：保留队伍切入操作节奏。'
        saved = client.post(endpoint, json={'action': 'EDIT', 'expected_revision': before['revision'], 'source_fingerprint': candidate['source_fingerprint'], 'edits': {editable['key']: text}})
        assert saved.status_code == 200, saved.text
        assert client.get(_url(run_id)).json()['draft'] == before['draft']
        restored = client.get(run_url).json()['authoring_numeric_proposal']
        candidate = restored['mechanic_decisions'][0]
        assert any(field['after'] == text for field in candidate['fields'])
        assert client.post(endpoint, json={'action': 'APPLY', 'expected_revision': before['revision'] - 1, 'source_fingerprint': candidate['source_fingerprint']}).status_code == 409
        assert client.post(endpoint, json={'action': 'APPLY', 'expected_revision': before['revision'], 'source_fingerprint': 'stale'}).status_code == 409
        invalid = client.post(endpoint, json={'action': 'APPLY', 'expected_revision': before['revision'], 'source_fingerprint': candidate['source_fingerprint'], 'edits': {editable['key']: '改为不产资源'}})
        assert invalid.status_code == 422
        accepted = client.post(endpoint, json={'action': 'APPLY', 'expected_revision': before['revision'], 'source_fingerprint': candidate['source_fingerprint']})
        assert accepted.status_code == 200, accepted.text
        current = client.get(_url(run_id)).json()
        assert '手动补充' in current['draft']['skills']['support']['description']
        review = client.get(run_url).json()['authoring_numeric_proposal']
        c2 = next(item for item in review['mechanic_decisions'] if item['id'] == '5A')
        rejected = client.post(endpoint[:-2]+'5A', json={'action': 'REJECT', 'expected_revision': current['revision'], 'source_fingerprint': c2['source_fingerprint']})
        assert rejected.status_code == 200
        assert client.get(_url(run_id)).json()['revision'] == current['revision']
        assert client.get(_url(run_id)).json()['draft']['numeric']['constellations'][1] == before['draft']['numeric']['constellations'][1]
        statuses = {item['id']: item['status'] for item in rejected.json()['generation_run']['authoring_numeric_proposal']['mechanic_decisions']}
        assert statuses == {'1A': 'APPLIED', '2A': 'PENDING', '3A': 'PENDING', '4A': 'PENDING', '5A': 'REJECTED', '6A': 'PENDING'}
        assert len(provider.requests) == 2
    finally:
        client.__exit__(None, None, None)


def _mark_run_legacy_full_for_browser(service, run_id):
    """Model a completed synthetic Run with the legacy review scope."""
    with PersistenceUnitOfWork(service.database_path) as unit:
        run = unit.combat_skillkit_generation_runs.get(run_id)
        legacy_scope = [item for item in run.scope if item != "product_workbench_vnext"]
        assert legacy_scope != run.scope
        unit.combat_skillkit_generation_runs.update(
            run_id,
            expected_revision=run.revision,
            scope=legacy_scope,
        )


@pytest.mark.combat_browser
@pytest.mark.skipif(os.environ.get('COMBAT_MECHANIC_DECISION_BROWSER') != '1', reason='Requires original port 3000')
def test_decisions_are_reviewed_by_real_clicks_without_accepting_the_whole_numeric_proposal(tmp_path):
    """Original UI; every API request is served by the existing isolated Fake app."""
    from playwright.sync_api import expect, sync_playwright

    service, provider, client, run_id, fixture = seeded_decision_service(tmp_path)
    _mark_run_legacy_full_for_browser(service, run_id)
    try:
        before = client.get(_url(run_id)).json()
        mutations = []
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={'width': 1600, 'height': 1100})

            def route_api(route):
                request = route.request
                path = '/api/' + request.url.split('/api/', 1)[1]
                if request.method != 'GET':
                    mutations.append((request.method, path))
                    assert path.startswith(_url(run_id))
                if path == '/api/settings/llm':
                    route.fulfill(json={'schema_version': 'web-llm-provider-settings/0.1', 'configuration_source': 'user_settings', 'configuration_status': 'ready', 'provider': 'deepseek', 'model': 'deepseek-flash', 'base_url': 'https://api.deepseek.com', 'api_key_configured': True, 'api_key_masked': '••••••••', 'credential_source': 'user_settings', 'providers': [], 'error_code': None})
                    return
                if path == '/api/combat-designer/provider-budget':
                    route.fulfill(json={
                        'schema_version': 'combat-provider-budget-status/1.0',
                        'guard_version': 'combat-provider-transport-budget/1.0',
                        'guard_enabled': True,
                        'ready': True,
                        'provider': 'fake',
                        'model': 'offline-fake',
                        'configuration_error': None,
                        'max_transport_attempts': 6,
                        'max_attempts_per_logical_call': 3,
                        'stage_b_max_auto_repairs': 1,
                        'output_token_budgets': {
                            'stage_a': 3072,
                            'stage_b_mechanics': 8192,
                            'stage_b_initial_values': 8192,
                            'stage_c': 8192,
                        },
                        'cost_estimate': 'UNKNOWN',
                    })
                    return
                response = client.request(request.method, path, content=request.post_data_buffer, headers={'Content-Type': 'application/json'})
                route.fulfill(status=response.status_code, body=response.content, content_type='application/json')

            page.route('**/api/**', route_api)
            page.goto('http://127.0.0.1:3000/skills?character_id=test_striker&draft_id=' + before['draft_id'] + '&run_id=' + run_id)
            editor = page.get_by_label('可编辑创作草稿')
            expect(editor).to_be_visible(timeout=30000)
            editor.locator('[data-product-step="numbers"]').click()
            review = editor.get_by_label('机制决策修正审核')
            expect(review).to_be_visible(timeout=15000)
            for identifier in ('1A', '2A', '3A', '4A', '5A', '6A'):
                review.get_by_role('button', name=f'{identifier} · 待审核', exact=True).click()
                card = review.locator(f'[data-decision-id="{identifier}"]')
                expect(card.get_by_role('heading', name='修改前', exact=True).first).to_be_visible()
                expect(card.get_by_role('heading', name='推荐修改', exact=True).first).to_be_visible()
            assert client.get(_url(run_id)).json()['draft'] == before['draft']
            review.get_by_role('button', name='1A · 待审核', exact=True).click()
            description = review.locator('textarea').first
            edited_description = description.input_value() + '\n人工补充：保留入场节奏。'
            description.fill(edited_description)
            review.get_by_role('button', name='保存 1A 描述修改', exact=True).click()
            expect(description).to_have_value(edited_description, timeout=15000)
            page.reload()
            expect(editor).to_be_visible(timeout=30000)
            editor.locator('[data-product-step="numbers"]').click()
            expect(review.locator('textarea').first).to_have_value(edited_description, timeout=15000)
            passive_description = review.locator('textarea').nth(1)
            passive_description.fill(passive_description.input_value() + '\n人工补充：被动只在下一次命中结算。')
            evidence = Path(os.environ.get('COMBAT_MECHANIC_DECISION_EVIDENCE', str(tmp_path)))
            evidence.mkdir(parents=True, exist_ok=True)
            review.screenshot(path=str(evidence / 'mechanic-decision-before-after.png'))
            review.get_by_role('button', name='接受 1A 修改', exact=True).click()
            expect(review.get_by_role('button', name='1A · 已应用', exact=True)).to_be_visible(timeout=15000)
            review.get_by_role('button', name='5A · 待审核', exact=True).click()
            revision_before_rejection = client.get(_url(run_id)).json()['revision']
            review.get_by_role('button', name='拒绝 5A 修改', exact=True).click()
            expect(review.get_by_role('button', name='5A · 已拒绝', exact=True)).to_be_visible(timeout=15000)
            assert client.get(_url(run_id)).json()['revision'] == revision_before_rejection
            # A genuine concurrent edit must reject a stale UI request, without
            # throwing away the pending candidate. Reload is explicit here.
            current = client.get(_url(run_id)).json()
            concurrent = copy.deepcopy(current['draft'])
            concurrent['creative_brief'] = '隔离测试的并发补充'
            changed = client.put(_url(run_id), json={'expected_revision': current['revision'], 'base_draft': current['draft'], 'draft': concurrent})
            assert changed.status_code == 200
            review.get_by_role('button', name='2A · 待审核', exact=True).click()
            review.get_by_role('button', name='接受 2A 修改', exact=True).click()
            expect(editor.get_by_text('草稿修订已变化；原建议和手动修改保留，请重新读取。', exact=False).first).to_be_visible(timeout=15000)
            page.reload()
            expect(editor).to_be_visible(timeout=30000)
            editor.locator('[data-product-step="numbers"]').click()
            for identifier in ('2A', '3A', '4A', '6A'):
                review.get_by_role('button', name=f'{identifier} · 待审核', exact=True).click()
                review.get_by_role('button', name=f'接受 {identifier} 修改', exact=True).click()
                expect(review.get_by_role('button', name=f'{identifier} · 已应用', exact=True)).to_be_visible(timeout=15000)
            numeric_review = editor.get_by_label('数值方案审核')
            expect(numeric_review.locator('[data-numeric-id="q_cost"]')).to_contain_text('不适用（已审核）')
            expect(numeric_review.get_by_role('button', name='接受并保存数值', exact=True)).to_be_disabled()
            editor.get_by_test_id('numeric-task-status').get_by_role('button', name='免费重新验证', exact=True).click()
            expect(numeric_review.get_by_role('button', name='接受并保存数值', exact=True)).to_be_disabled()
            page.reload()
            expect(editor).to_be_visible(timeout=30000)
            editor.locator('[data-product-step="numbers"]').click()
            expect(review.get_by_role('button', name='5A · 已拒绝', exact=True)).to_be_visible(timeout=15000)
            for identifier in ('1A', '2A', '3A', '4A', '6A'):
                expect(review.get_by_role('button', name=f'{identifier} · 已应用', exact=True)).to_be_visible()
            review.get_by_role('button', name='2A · 已应用', exact=True).click()
            review.screenshot(path=str(evidence / 'mechanic-decisions-after-reload.png'))
            browser.close()
        after = client.get(_url(run_id)).json()
        assert after['draft']['creative_brief'] == '隔离测试的并发补充'
        assert '人工补充：保留入场节奏' in after['draft']['skills']['support']['description']
        assert '人工补充：被动只在下一次命中结算' in after['draft']['skills']['passive']['description']
        assert after['draft']['numeric']['constellations'][1] == before['draft']['numeric']['constellations'][1]
        assert after['draft']['numeric']['constellations'][2] == before['draft']['numeric']['constellations'][2]
        assert after['draft']['skills'].get('r') == before['draft']['skills'].get('r')
        assert after['draft']['r_status'] == before['draft']['r_status'] == 'NO_SKILL'
        assert after['draft']['numeric']['values'] == before['draft']['numeric']['values']
        assert len(provider.requests) == 2
        assert mutations
    finally:
        client.__exit__(None, None, None)
