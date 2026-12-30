"""Current review eligibility must not inherit an obsolete naming policy."""

import copy

from fastapi.testclient import TestClient
from test_combat_authoring_names import (
    _assert_authoring_draft_unchanged,
    _name_response,
    _start_authoring,
    _url,
)
from test_combat_designer_staged_generation import _service
from test_combat_skill_naming_hard_negative import _post_name, _provider_with_names, _response

from persistence import PersistenceUnitOfWork
from web.app import create_app
from web.services.combat_designer import _pending_authoring_name_proposals

SAVED_SEPARATOR_NAMES = [
    "狡黠回旋·采样截取", "街声回旋·提前收拍", "回旋拾音·未尽节拍", "嘲风回旋·截拍重掷",
]


# skill-name-open-form/2 permits separators. Placeholder text remains unusable
# even for historical proposals that did not record a naming intent.
INVALID_NAMES = ["待命名", "技能名称", "TBD", "候选1"]


def _legacy_audit(names=INVALID_NAMES):
    response = _name_response("skill", "e", ["e"], "")
    template = response["items"][0]["candidates"][0]
    response["items"][0]["candidates"] = [{**template, "name": name} for name in names]
    return {"stage": "authoring_name", "attempt_id": "a" * 32, "attempt_state": "COMPLETED", "outcome": "SUCCEEDED", "target_type": "skill", "target_id": "e", "target_ids": ["e"], "expected_revision": 1, "proposal_payload": response}


def test_historical_separator_names_remain_reviewable_without_rewriting_the_audit():
    audits = [_legacy_audit(SAVED_SEPARATOR_NAMES)]
    before = copy.deepcopy(audits)
    proposal = _pending_authoring_name_proposals(audits, {"revision": 1})[0]
    candidates = proposal["proposal"]["items"][0]["candidates"]
    assert proposal["eligibility_status"] == "AVAILABLE"
    assert [item["name"] for item in candidates] == SAVED_SEPARATOR_NAMES
    assert all(item["eligibility"] == "AVAILABLE" for item in candidates)
    assert proposal["hard_errors"] == []
    assert audits == before


def test_saved_four_names_load_as_invalid_without_rewriting_the_audit():
    audits = [_legacy_audit()]
    before = copy.deepcopy(audits)
    proposal = _pending_authoring_name_proposals(audits, {"revision": 1})[0]
    assert proposal["eligibility_status"] == "INVALIDATED"
    candidates = proposal["proposal"]["items"][0]["candidates"]
    assert [candidate["name"] for candidate in candidates] == INVALID_NAMES
    assert all(candidate["eligibility"] == "INVALIDATED" for candidate in candidates)
    assert all(error["severity"] == "HARD_ERROR" for error in proposal["hard_errors"])
    assert [error["rule_code"] for error in proposal["hard_errors"]] == ["NAME_PLACEHOLDER"] * 4
    assert audits == before


def _seed_saved_candidate_audit(service, run_id, revision, names=INVALID_NAMES):
    """Insert only synthetic historical audit data, never a real character write."""
    legacy = _legacy_audit(names)
    legacy["expected_revision"] = revision
    with PersistenceUnitOfWork(service.database_path) as unit:
        run = unit.combat_skillkit_generation_runs.get(run_id)
        unit.combat_skillkit_generation_runs.update(run_id, expected_revision=run.revision, audits=[*run.audits, legacy])
    return legacy


def test_history_read_and_all_four_direct_apply_requests_cannot_write(tmp_path):
    provider = _provider_with_names()
    service, world = _service(tmp_path, provider)
    canon_before = world.get_character("test_striker").kit
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        before = client.get(_url(run_id)).json()
        legacy = _seed_saved_candidate_audit(service, run_id, before["revision"])
        response = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()
        assert response["authoring_name_proposals"][0]["eligibility_status"] == "INVALIDATED"
        # The linked Run projection includes the manually seeded pending audit.
        seeded = client.get(_url(run_id)).json()
        _assert_authoring_draft_unchanged(before, seeded)
        for index in range(4):
            rejected = client.post(f"{_url(run_id)}/name-proposals/{legacy['attempt_id']}/apply", json={"target_id": "e", "candidate_index": index, "expected_revision": before["revision"]})
            assert rejected.status_code == 422
            assert rejected.json()["error"]["details"]["severity"] == "HARD_ERROR"
        assert client.get(_url(run_id)).json() == seeded
        with PersistenceUnitOfWork(service.database_path) as unit:
            assert unit.combat_skillkit_generation_runs.get(run_id).audits[-1] == legacy
        assert len(provider.requests) == 2  # Only controlled Stage A/B fixture setup.
    assert world.get_character("test_striker").kit == canon_before


def test_fresh_names_replace_invalid_review_without_reject_and_preserve_history(tmp_path):
    provider = _provider_with_names(_response(["借过", "Encore"]))
    service, world = _service(tmp_path, provider)
    canon_before = world.get_character("test_striker").kit
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        before = client.get(_url(run_id)).json()
        legacy = _seed_saved_candidate_audit(service, run_id, before["revision"])
        fresh = _post_name(client, run_id, before["revision"])
        assert fresh.status_code == 200, fresh.text
        proposal = fresh.json()
        assert proposal["eligibility_status"] == "AVAILABLE"
        assert len(provider.requests) == 3
        with PersistenceUnitOfWork(service.database_path) as unit:
            old = next(a for a in unit.combat_skillkit_generation_runs.get(run_id).audits if a.get("attempt_id") == legacy["attempt_id"])
            assert old["proposal_payload"] == legacy["proposal_payload"]
            assert old["superseded_by"] == proposal["attempt_id"]
            assert old["proposal_superseded"] is True
            assert not old.get("proposal_rejected")
        active = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()["authoring_name_proposals"]
        assert [p["attempt_id"] for p in active] == [proposal["attempt_id"]]
        applied = client.post(f"{_url(run_id)}/name-proposals/{proposal['attempt_id']}/apply", json={"target_id": "e", "candidate_index": 1, "expected_revision": before["revision"]})
        assert applied.status_code == 200
        expected = copy.deepcopy(before["draft"])
        expected["skills"]["e"]["name"] = "Encore"
        assert client.get(_url(run_id)).json()["draft"] == expected
        # A resolved replacement must not resurrect the old invalid review.
        assert client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()["authoring_name_proposals"] == []
    assert world.get_character("test_striker").kit == canon_before


def test_partially_invalid_history_keeps_original_candidate_indices(tmp_path):
    provider = _provider_with_names()
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        before = client.get(_url(run_id)).json()
        legacy = _seed_saved_candidate_audit(service, run_id, before["revision"], [INVALID_NAMES[0], "借过", INVALID_NAMES[1], "Encore"])
        projected = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()["authoring_name_proposals"][0]
        assert projected["eligibility_status"] == "PARTIALLY_INVALIDATED"
        candidates = projected["proposal"]["items"][0]["candidates"]
        assert [i for i, c in enumerate(candidates) if c["eligibility"] == "AVAILABLE"] == [1, 3]
        applied = client.post(f"{_url(run_id)}/name-proposals/{legacy['attempt_id']}/apply", json={"target_id": "e", "candidate_index": 3, "expected_revision": before["revision"]})
        assert applied.status_code == 200
        assert client.get(_url(run_id)).json()["draft"]["skills"]["e"]["name"] == "Encore"
        assert len(provider.requests) == 2


def test_failed_regeneration_keeps_invalid_history_recoverable(tmp_path):
    provider = _provider_with_names(_response(INVALID_NAMES), _response(INVALID_NAMES))
    service, _ = _service(tmp_path, provider)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        run_id = _start_authoring(client)
        before = client.get(_url(run_id)).json()
        legacy = _seed_saved_candidate_audit(service, run_id, before["revision"])
        seeded = client.get(_url(run_id)).json()
        result = _post_name(client, run_id, before["revision"])
        assert result.status_code == 422
        assert len(provider.requests) == 4
        invalid_review = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()["authoring_name_proposals"][0]
        assert invalid_review["attempt_id"] == legacy["attempt_id"]
        assert invalid_review["eligibility_status"] == "INVALIDATED"
        with PersistenceUnitOfWork(service.database_path) as unit:
            old = next(a for a in unit.combat_skillkit_generation_runs.get(run_id).audits if a.get("attempt_id") == legacy["attempt_id"])
            assert old == legacy
        after = client.get(_url(run_id)).json()
        _assert_authoring_draft_unchanged(before, after)
        assert after["finalization_blockers"] == seeded["finalization_blockers"]
        assert after["linked_generation_run"]["authoring_name_proposals"] == [invalid_review]
