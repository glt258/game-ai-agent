"""Regression coverage for the Typed Authoring Draft → NumericTarget contract."""
from __future__ import annotations

from copy import deepcopy

from combat_typed_fixtures import bound_draft, synthetic_concept, typed_damage, typed_skill

from character_intelligence.combat_numeric_references import build_authoring_numeric_catalog
from character_intelligence.combat_skillkit_creative_ir import (
    CombatAuthoringDraftV1,
    authoring_skill_mechanic_status,
    numeric_action_target_id,
)
from web.services.combat_designer import _prepare_authoring_draft_mechanic_state


def test_saved_typed_skill_is_the_numeric_catalog_source_without_audit():
    skill = typed_skill("e", [typed_damage("命中一段"), typed_damage("命中二段")])
    draft = bound_draft(skills={"e": skill})

    catalog_without_audit = build_authoring_numeric_catalog(draft)
    catalog_with_irrelevant_audit = build_authoring_numeric_catalog(
        draft, [{"stage": "authoring_skill", "outcome": "FAILED", "proposal_ir": {"text": "ignored"}}]
    )

    expected = {
        numeric_action_target_id("e", "main", action)
        for action in skill.actions
    }
    assert expected.issubset(catalog_without_audit.targets)
    assert catalog_without_audit.digest == catalog_with_irrelevant_audit.digest
    assert all(target["field_path"].startswith("skills.e.mechanic_ir.main.actions.") for key, target in catalog_without_audit.targets.items() if key in expected)
    assert not any(gap["rule_code"] == "TYPED_MECHANIC_SOURCE_MISSING" for gap in catalog_without_audit.gaps)


def test_action_reordering_preserves_numeric_ids_and_catalog_digest():
    actions = [typed_damage("第一击"), typed_damage("第二击")]
    first = bound_draft(skills={"e": typed_skill("e", actions)})
    reordered = bound_draft(skills={"e": typed_skill("e", list(reversed(actions)))})

    first_catalog = build_authoring_numeric_catalog(first)
    reordered_catalog = build_authoring_numeric_catalog(reordered)

    assert set(first_catalog.targets) == set(reordered_catalog.targets)
    assert first_catalog.digest == reordered_catalog.digest


def test_missing_or_stale_typed_sources_save_as_gaps_without_text_inference():
    legacy = CombatAuthoringDraftV1.model_validate({
        "run_id": "legacy", "core_concept": synthetic_concept(),
        "skills": {"e": {"name": "合成E", "description": "伤害提升并持续8秒", "trigger": "E", "actions": [
            "damage · 命中 · selected_enemy · percent_atk · 造成伤害并获得2层资源",
        ]}},
        "states": ["采样 · timed · 持续8秒"],
        "numeric": {"values": [{"authoring_id": "old_value", "label": "旧倍率", "value": "42", "unit": "%ATK"}]},
    })
    catalog = build_authoring_numeric_catalog(legacy)

    assert not any(target["kind"] == "damage" for target in catalog.targets.values())
    assert not any(target["kind"] == "state_duration" for target in catalog.targets.values())
    assert any(gap["rule_code"] == "TYPED_MECHANIC_SOURCE_MISSING" for gap in catalog.gaps)
    assert any(gap["rule_code"] == "TYPED_STATE_SOURCE_MISSING" for gap in catalog.gaps)
    assert any(gap["rule_code"] == "SAVED_NUMERIC_TARGET_UNRESOLVED" for gap in catalog.gaps)
    assert "saved_old_value" not in catalog.targets
    assert legacy.numeric.values[0].value == 42


def test_manual_text_edit_can_be_saved_but_cannot_reuse_old_typed_ir_silently():
    current = bound_draft(skills={"e": typed_skill("e", [typed_damage("命中")])})
    proposed = current.model_copy(deep=True)
    proposed.skills["e"].actions[0] = "damage · 新条件 · selected_enemy · percent_atk · 新说明"

    saved_unconfirmed = _prepare_authoring_draft_mechanic_state(current, proposed, {})
    assert authoring_skill_mechanic_status(saved_unconfirmed.skills["e"]) == "NEEDS_REVIEW"
    catalog = build_authoring_numeric_catalog(saved_unconfirmed)
    assert not any(target.get("skill_slot") == "e" and target["kind"] == "damage" for target in catalog.targets.values())
    assert any(gap["rule_code"] == "TYPED_MECHANIC_TEXT_OUT_OF_SYNC" for gap in catalog.gaps)

    confirmed = _prepare_authoring_draft_mechanic_state(
        current,
        proposed,
        {"confirm_mechanic_text_slots": ["e"]},
    )
    assert authoring_skill_mechanic_status(confirmed.skills["e"]) == "CURRENT"
    assert any(target.get("skill_slot") == "e" and target["kind"] == "damage" for target in build_authoring_numeric_catalog(confirmed).targets.values())


def test_name_and_description_edits_do_not_stale_machine_semantics():
    current = bound_draft(skills={"e": typed_skill("e", [typed_damage("命中")])})
    proposed = current.model_copy(deep=True)
    proposed.skills["e"].name = "新标题"
    proposed.skills["e"].description = "更易读的中文说明。"

    saved = _prepare_authoring_draft_mechanic_state(current, proposed, {})
    assert authoring_skill_mechanic_status(saved.skills["e"]) == "CURRENT"
    assert build_authoring_numeric_catalog(saved).digest == build_authoring_numeric_catalog(current).digest


def test_timed_state_target_uses_typed_lifecycle_and_stable_state_id():
    state = {"state_id": "test_window", "name": "测试窗口", "purpose": "条件命中标记", "lifecycle": "timed"}
    creator = {
        "kind": "state_apply", "machine_event": "direct_hit", "trigger_text": "命中",
        "target": "selected_enemy", "reference_id": "test_window", "state_operation": "create",
    }
    draft = bound_draft(skills={"e": typed_skill("e", [creator])}, states=[state])
    catalog = build_authoring_numeric_catalog(draft)

    target = catalog.targets["state_test_window_duration_seconds"]
    assert target["field_path"] == "states.test_window.duration_seconds"
    assert target["state_id"] == "test_window"
    assert not any(gap["rule_code"] == "TYPED_STATE_SOURCE_MISSING" for gap in catalog.gaps)


def test_action_target_id_uses_compiler_identity_not_list_position():
    skill = typed_skill("e", [typed_damage("一击"), typed_damage("二击")])
    first_ids = {
        action.trigger_text: numeric_action_target_id("e", "main", action)
        for action in skill.actions
    }
    reordered = typed_skill("e", list(reversed([typed_damage("一击"), typed_damage("二击")])))
    reordered_ids = {
        action.trigger_text: numeric_action_target_id("e", "main", action)
        for action in reordered.actions
    }
    assert first_ids == reordered_ids
    assert len(set(first_ids.values())) == 2


def test_partial_and_unfinished_drafts_remain_serializable():
    draft = CombatAuthoringDraftV1.model_validate({"run_id": "partial", "skills": {"e": {"name": "手动草稿", "trigger": "", "actions": ["还未完成"]}}})
    reloaded = CombatAuthoringDraftV1.model_validate(draft.model_dump(mode="json"))

    assert reloaded.skills["e"].actions == ["还未完成"]
    assert reloaded.typed_mechanic_program is None
    assert any(gap["rule_code"] == "TYPED_MECHANIC_SOURCE_MISSING" for gap in build_authoring_numeric_catalog(reloaded).gaps)


def test_fake_stage_b_accept_save_reload_and_numeric_accept_need_no_audit_reconstruction(tmp_path):
    """Exercise the real draft API and Numeric proposal accept path in isolated SQLite."""
    import json

    from fastapi.testclient import TestClient
    from test_combat_authoring_names import _authoring_response, _start_authoring, _url
    from test_combat_designer_staged_generation import FakeProvider, _service
    from test_combat_numeric_generation_browser import (
        _complete_numeric_proposal,
        _numeric_proposal_with_basis,
    )
    from test_combat_skillkit_compact_generation import _concept_v2

    from persistence import PersistenceUnitOfWork
    from web.app import create_app
    from web.services.combat_designer import _authoring_c3_rule_values

    concept = _concept_v2()
    authoring = _authoring_response()
    authoring["mechanism_notes"] = []
    proposal = _numeric_proposal_with_basis(_complete_numeric_proposal(authoring, concept))
    provider = FakeProvider([
        (json.dumps(concept.model_dump(mode="json"), ensure_ascii=False), "stop"),
        (json.dumps(authoring, ensure_ascii=False), "stop"),
        (json.dumps(proposal, ensure_ascii=False), "stop"),
    ])
    service, _ = _service(tmp_path, provider)
    database_path = tmp_path / "typed-authoring.sqlite3"

    with TestClient(create_app(database_path=database_path, combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        url = _url(run_id)
        first = client.get(url)
        assert first.status_code == 200, first.text
        initial = first.json()
        preview = initial["typed_mechanic_preview"]
        accepted_stage_b = deepcopy(initial["draft"])
        accepted_stage_b["typed_states"] = [item["typed_state"] for item in preview["states"]]
        for slot, mechanic in preview["skills"].items():
            accepted_stage_b["skills"][slot]["typed_mechanic"] = mechanic
        typed_save = client.put(url, json={
            "expected_revision": initial["revision"],
            "draft": accepted_stage_b,
            "structured_mechanic_slots": list(preview["skills"]),
            "confirm_structured_mechanic_slots": list(preview["skills"]),
            "confirm_structured_states": True,
            "structured_state_sources": [{
                "source_index": item["source_index"],
                "kind": "state",
                "state_id": item["typed_state"]["state_id"],
            } for item in preview["states"]],
        })
        assert typed_save.status_code == 200, typed_save.text
        initial = typed_save.json()
        c3_effect, c3_slots = _authoring_c3_rule_values(include_r=False)
        constellations = [
            {"id": f"C{index}", "name": f"合成命座{index}", "effect": f"合成测试效果{index}"}
            for index in range(1, 7)
        ]
        constellations[2].update({
            "effect": c3_effect,
            "progression_modifiers": {"skill_level_bonus": 3, "skill_slots": c3_slots},
        })
        seeded = client.put(url, json={
            "expected_revision": initial["revision"],
            "base_draft": initial["draft"],
            "draft": {**initial["draft"], "numeric": {
                "schema_version": "combat_authoring_numeric_ir_v1",
                "values": [], "constellations": constellations, "rotations": [],
            }},
        })
        assert seeded.status_code == 200, seeded.text
        saved = seeded.json()
        assert saved["typed_mechanic_sync"]["skills"]["e"] == "CURRENT"
        assert saved["draft"]["skills"]["e"]["typed_mechanic"]["status"] == "DEFINED"
        assert saved["draft"]["typed_states"] is not None
        digest_before = saved["numeric_target_catalog"]["catalog_digest"]
        target_ids_before = {target["key"] for target in saved["numeric_target_catalog"]["targets"]}

        # Removing invocation history must not affect the persisted mechanism or target catalog.
        with PersistenceUnitOfWork(service.database_path) as unit:
            run = unit.combat_skillkit_generation_runs.get(run_id)
            unit.combat_skillkit_generation_runs.update(run_id, expected_revision=run.revision, audits=[])
        reopened = client.get(url).json()
        assert reopened["draft_id"] == saved["draft_id"]
        assert reopened["revision"] == saved["revision"]
        assert reopened["numeric_target_catalog"]["catalog_digest"] == digest_before
        assert {target["key"] for target in reopened["numeric_target_catalog"]["targets"]} == target_ids_before

        generated = client.post(f"{url}/propose-numeric", json={
            "expected_revision": reopened["revision"],
            "proposal_scope": "numbers",
        })
        assert generated.status_code == 200, generated.text
        numeric_proposal = generated.json()
        selected = numeric_proposal["numeric"]["values"][0]
        proposed_draft = deepcopy(reopened["draft"])
        proposed_draft["numeric"] = {
            "schema_version": "combat_authoring_numeric_ir_v1",
            "values": [selected],
            "constellations": reopened["draft"]["numeric"]["constellations"],
            "rotations": reopened["draft"]["numeric"]["rotations"],
        }
        accepted = client.put(url, json={
            "expected_revision": reopened["revision"],
            "base_draft": reopened["draft"],
            "draft": proposed_draft,
            "accepted_numeric_proposal_id": numeric_proposal["attempt_id"],
            "accepted_numeric_value_ids": [selected["authoring_id"]],
        })
        assert accepted.status_code == 200, accepted.text
        after = accepted.json()
        saved_value = after["draft"]["numeric"]["values"][0]
        assert saved_value["target_id"] in target_ids_before
        assert saved_value["target_fingerprint"]
        assert after["draft"]["skills"]["e"]["typed_mechanic"]["status"] == "DEFINED"

        reloaded = client.get(url).json()
        assert reloaded["draft_id"] == saved["draft_id"]
        assert reloaded["draft"]["numeric"]["values"][0]["target_id"] == saved_value["target_id"]
        assert reloaded["numeric_target_catalog"]["catalog_digest"] == digest_before
