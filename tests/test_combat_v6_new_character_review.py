"""Read-only discovery and presentation contracts for persisted V6 candidates."""

import copy
import json

from fastapi.testclient import TestClient
from test_combat_designer_staged_generation import (
    BRIEF,
    CHARACTER_ID,
    FakeProvider,
    _concept_v2,
    _create_v6_input_draft,
    _integrated_numeric_proposal,
    _mechanics_v2,
    _poll,
    _service,
    _start_v6,
)

from persistence import PersistenceUnitOfWork
from web.app import create_app


def _review_app(tmp_path, *, invalid_response=False):
    concept = _concept_v2()
    mechanics = _mechanics_v2()
    numeric = _integrated_numeric_proposal(concept, mechanics)
    responses = [
        (json.dumps(item.model_dump(mode="json")), "stop")
        for item in (concept, mechanics, numeric, numeric) * 2
    ]
    provider = FakeProvider([("{invalid", "stop")] * 8 if invalid_response else responses)
    service, _ = _service(tmp_path, provider)
    source = _create_v6_input_draft(service)
    app = create_app(database_path=service.database_path, combat_designer_service=service)
    return service, source, app


def test_v6_review_exposes_exact_candidate_target_metadata(tmp_path):
    _service, source, app = _review_app(tmp_path)
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        run = _poll(client, _start_v6(client, source.draft_id, source.revision)["run_id"])
        assert run["status"] == "SUCCEEDED", run.get("error")
        design = run["integrated_numeric_design"]
        targets = {target["key"]: target for target in design["candidate_targets"]}
        assert set(targets) == {value["target_id"] for value in design["initial"]["proposal"]["values"]}
        assert all(target["field_path"] and target["unit"] for target in targets.values())


def test_v6_discovery_filters_draft_prioritizes_pending_and_keeps_get_read_only(tmp_path):
    service, source, app = _review_app(tmp_path)
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        run = _poll(client, _start_v6(client, source.draft_id, source.revision)["run_id"])
        assert run["status"] == "SUCCEEDED", run.get("error")
        # A later failed Run must remain visible in history without hiding the
        # earlier complete pending candidate for this exact Draft.
        with PersistenceUnitOfWork(service.database_path) as unit:
            original = unit.combat_skillkit_generation_runs.get(run["run_id"])
            later = unit.combat_skillkit_generation_runs.create(
                run_id="later-failed-run",
                character_id=CHARACTER_ID, source_fingerprint=original.source_fingerprint,
                brief=BRIEF, character_context=original.character_context,
                provider=original.provider, model=original.model, scope=original.scope,
                base_kit=original.base_kit, pipeline_version=6,
            )
            unit.combat_skillkit_generation_runs.update(later.run_id, status="FAILED")
        url = "/api/combat-designer/ai/generation-runs/latest"
        params = {"character_id": CHARACTER_ID, "generation_contract": "combat_designer_v6_unified", "authoring_draft_id": source.draft_id}
        before = client.get(f"/api/combat-designer/ai/generation-runs/{run['run_id']}").json()
        recovered = client.get(url, params=params).json()
        assert recovered["run_id"] == run["run_id"]
        assert recovered["candidate_recovery"]["status"] == "PENDING"
        assert recovered["candidate_recovery"]["history_count"] == 2
        assert client.get(url, params={**params, "authoring_draft_id": "unrelated-draft"}).json() is None
        assert client.get(url, params={**params, "character_id": "another-character"}).json() is None
        assert client.get(f"/api/combat-designer/ai/generation-runs/{run['run_id']}").json() == before
        changed_source = client.get(url, params={**params, "source_fingerprint": "different-profile"}).json()
        assert changed_source["candidate_recovery"]["status"] == "STALE"
        with PersistenceUnitOfWork(service.database_path) as unit:
            assert unit.combat_skillkit_drafts.get(source.draft_id).revision == source.revision
            edited = copy.deepcopy(source.payload)
            edited["creative_brief"] = "保存后的新设计要求"
            unit.combat_skillkit_drafts.update(source.draft_id, source.revision, payload=edited, source_fingerprint=source.source_fingerprint)
        stale = client.get(url, params=params).json()
        assert stale["candidate_recovery"]["status"] == "STALE"


def test_v6_discovery_distinguishes_applied_runs_from_pending_and_rejected(tmp_path):
    _service, source, app = _review_app(tmp_path)
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        earlier = _poll(client, _start_v6(client, source.draft_id, source.revision)["run_id"])
        later = _poll(client, _start_v6(client, source.draft_id, source.revision)["run_id"])
        assert earlier["run_id"] != later["run_id"]
        # Repository timestamps have second precision. Equal timestamps use the
        # stable Run ID tie breaker, rather than test/process completion order.
        run = max((earlier, later), key=lambda item: (item["created_at"], item["run_id"]))
        params = {"character_id": CHARACTER_ID, "generation_contract": "combat_designer_v6_unified", "authoring_draft_id": source.draft_id}
        url = "/api/combat-designer/ai/generation-runs/latest"
        assert client.get(url, params=params).json()["run_id"] == run["run_id"]
        selection = {"mode": "PARTIAL", "skill_slots": ["support"], "numeric_target_ids": [], "constellation_ids": [], "numeric_source_default": "INITIAL", "numeric_source_overrides": {}, "include_core_concept": False, "include_states": False}
        applied = client.post(f"/api/combat-designer/ai/generation-runs/{run['run_id']}/authoring-draft/apply-candidate", json={"expected_draft_revision": source.revision, "selection": selection})
        assert applied.status_code == 200, applied.text
        recovered = client.get(url, params=params).json()
        assert recovered["run_id"] == run["run_id"]
        assert recovered["candidate_recovery"]["status"] == "ACCEPTED"
        assert recovered["candidate_recovery"]["history_count"] == 2
        reject_url = f"/api/combat-designer/ai/generation-runs/{run['run_id']}/authoring-draft/proposals/{run['run_id']}/reject"
        assert client.post(reject_url).status_code == 409
        assert client.get(url, params=params).json()["candidate_recovery"]["status"] == "ACCEPTED"


def test_v6_rejection_survives_discovery_is_idempotent_and_does_not_modify_draft(tmp_path):
    service, source, app = _review_app(tmp_path)
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        run = _poll(client, _start_v6(client, source.draft_id, source.revision)["run_id"])
        params = {"character_id": CHARACTER_ID, "generation_contract": "combat_designer_v6_unified", "authoring_draft_id": source.draft_id}
        url = "/api/combat-designer/ai/generation-runs/latest"
        reject_url = f"/api/combat-designer/ai/generation-runs/{run['run_id']}/authoring-draft/proposals/{run['run_id']}/reject"
        rejected = client.post(reject_url)
        assert rejected.status_code == 200, rejected.text
        once = rejected.json()["revision"]
        assert client.post(reject_url).json()["revision"] == once
        assert client.get(url, params=params).json()["candidate_recovery"]["status"] == "REJECTED"
        selection = {"mode": "FULL", "skill_slots": [], "constellation_ids": [], "numeric_target_ids": []}
        blocked = client.post(f"/api/combat-designer/ai/generation-runs/{run['run_id']}/authoring-draft/apply-candidate", json={"expected_draft_revision": source.revision, "selection": selection})
        assert blocked.status_code == 409
        with PersistenceUnitOfWork(service.database_path) as unit:
            unchanged = unit.combat_skillkit_drafts.get(source.draft_id)
            assert unchanged.revision == source.revision
            assert unchanged.payload == source.payload
        assert client.get(url, params={**params, "source_fingerprint": "different-profile"}).json()["candidate_recovery"]["status"] == "REJECTED"


def test_failed_generation_is_history_and_never_restored_as_pending_candidate(tmp_path):
    service, source, app = _review_app(tmp_path, invalid_response=True)
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        run = _poll(client, _start_v6(client, source.draft_id, source.revision)["run_id"])
        assert run["status"] == "FAILED"
        response = client.get("/api/combat-designer/ai/generation-runs/latest", params={
            "character_id": CHARACTER_ID, "generation_contract": "combat_designer_v6_unified",
            "authoring_draft_id": source.draft_id,
        }).json()
        assert response["run_id"] == run["run_id"]
        assert response["candidate_recovery"]["status"] == "FAILED"
        assert client.get(f"/api/combat-designer/ai/generation-runs/{run['run_id']}").json() == run
        with PersistenceUnitOfWork(service.database_path) as unit:
            assert unit.combat_skillkit_drafts.get(source.draft_id).payload == source.payload
