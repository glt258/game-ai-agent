"""Regression tests for V6 candidate acceptance transaction boundaries."""

from __future__ import annotations

import contextvars
import copy
import json
import threading
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient
from test_combat_designer_staged_generation import (
    FakeProvider,
    _concept_v2,
    _create_v6_input_draft,
    _integrated_numeric_proposal,
    _mechanics_v2,
    _poll,
    _service,
    _start_v6,
)

import web.services.combat_designer as combat_designer_module
from persistence import PersistenceUnitOfWork
from persistence.combat_skillkit_generation_runs import (
    CombatSkillKitGenerationRunRepository,
)
from persistence.errors import PersistenceWriteConflictError
from web.app import create_app
from web.errors import WebApplicationError


def _candidate_acceptance_scenario(tmp_path):
    concept = _concept_v2()
    mechanics = _mechanics_v2()
    numeric = _integrated_numeric_proposal(concept, mechanics)
    responses = [
        (json.dumps(item.model_dump(mode="json"), ensure_ascii=False), "stop")
        for item in (concept, mechanics, numeric, numeric)
    ]
    service, _ = _service(tmp_path, FakeProvider(responses))
    source = _create_v6_input_draft(service)
    app = create_app(
        database_path=service.database_path,
        combat_designer_service=service,
    )

    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        started = _start_v6(client, source.draft_id, source.revision)
        run = _poll(client, started["run_id"])

    assert run["status"] == "SUCCEEDED", run.get("error")
    return service, source, app, run


def _support_acceptance_selection():
    return {
        "mode": "PARTIAL",
        "skill_slots": ["support"],
        "constellation_ids": [],
        "numeric_target_ids": [],
        "numeric_source_default": "INITIAL",
        "numeric_source_overrides": {},
        "include_core_concept": False,
        "include_states": False,
    }


def _acceptance_url(run_id: str) -> str:
    return (
        f"/api/combat-designer/ai/generation-runs/{run_id}"
        "/authoring-draft/apply-candidate"
    )


def test_v6_candidate_acceptance_retry_does_not_add_a_second_revision(tmp_path):
    service, source, app, run = _candidate_acceptance_scenario(tmp_path)
    payload = {
        "expected_draft_revision": source.revision,
        "selection": _support_acceptance_selection(),
    }

    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        accepted = client.post(_acceptance_url(run["run_id"]), json=payload)
        retried = client.post(_acceptance_url(run["run_id"]), json=payload)
        latest_revision_retried = client.post(
            _acceptance_url(run["run_id"]),
            json={**payload, "expected_draft_revision": source.revision + 1},
        )

    assert accepted.status_code == 200, accepted.text
    assert retried.status_code == 409, retried.text
    assert latest_revision_retried.status_code == 409, latest_revision_retried.text
    assert latest_revision_retried.json()["error"]["code"] == "COMBAT_V6_CANDIDATE_SCOPE_ALREADY_ACCEPTED"
    assert accepted.json()["draft"]["revision"] == source.revision + 1

    with PersistenceUnitOfWork(service.database_path) as unit:
        draft = unit.combat_skillkit_drafts.get(source.draft_id)
        persisted_run = unit.combat_skillkit_generation_runs.get(run["run_id"])

    assert draft.revision == source.revision + 1
    assert draft.payload["skills"]["support"]["name"] != source.payload["skills"]["support"]["name"]
    acceptance_audits = [
        audit for audit in persisted_run.audits
        if audit.get("stage") == "v6_candidate_acceptance"
    ]
    assert len(acceptance_audits) == 1
    assert acceptance_audits[0]["draft_id"] == source.draft_id
    assert acceptance_audits[0]["from_revision"] == source.revision
    assert acceptance_audits[0]["to_revision"] == source.revision + 1
    assert acceptance_audits[0]["candidate_fingerprint"]
    assert acceptance_audits[0]["source_fingerprint"] == source.source_fingerprint
    assert len(acceptance_audits[0]["acceptance_fingerprint"]) == 64
    assert acceptance_audits[0]["acceptance_kind"] == "INITIAL"
    assert acceptance_audits[0]["acceptance_status_after"] == "PARTIAL"
    assert acceptance_audits[0]["selection"] == accepted.json()["generation_run"]["audits"][-1]["selection"]
    assert persisted_run.revision == run["revision"] + 1


def test_v6_full_acceptance_cannot_be_replayed_at_the_latest_draft_revision(tmp_path):
    service, source, _app, run = _candidate_acceptance_scenario(tmp_path)
    payload = {
        "expected_draft_revision": source.revision,
        "selection": {"mode": "FULL", "numeric_source_default": "INITIAL"},
    }

    accepted = service.apply_v6_candidate(run["run_id"], payload)
    replay = None
    try:
        replay = service.apply_v6_candidate(
            run["run_id"],
            {**payload, "expected_draft_revision": accepted["draft"]["revision"]},
        )
    except WebApplicationError as error:
        assert error.status_code == 409
        assert error.code == "COMBAT_V6_CANDIDATE_SCOPE_ALREADY_ACCEPTED"
        assert any(
            blocker["code"] == "V6_CANDIDATE_SCOPE_ALREADY_ACCEPTED"
            for blocker in error.details["blockers"]
        )
    assert replay is None

    with PersistenceUnitOfWork(service.database_path) as unit:
        draft = unit.combat_skillkit_drafts.get(source.draft_id)
        persisted_run = unit.combat_skillkit_generation_runs.get(run["run_id"])
    assert draft.revision == source.revision + 1
    assert sum(
        audit.get("stage") == "v6_candidate_acceptance"
        for audit in persisted_run.audits
    ) == 1


def test_v6_disjoint_partial_acceptances_remain_available(tmp_path):
    service, source, app, run = _candidate_acceptance_scenario(tmp_path)
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        first = client.post(
            _acceptance_url(run["run_id"]),
            json={
                "expected_draft_revision": source.revision,
                "selection": _support_acceptance_selection(),
            },
        )
        second = client.post(
            _acceptance_url(run["run_id"]),
            json={
                "expected_draft_revision": source.revision + 1,
                "selection": {
                    "mode": "PARTIAL",
                    "skill_slots": [],
                    "constellation_ids": ["C1"],
                    "numeric_target_ids": [],
                    "numeric_source_default": "INITIAL",
                    "numeric_source_overrides": {},
                    "include_core_concept": False,
                    "include_states": False,
                },
            },
        )

    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert second.json()["draft"]["revision"] == source.revision + 2
    with PersistenceUnitOfWork(service.database_path) as unit:
        persisted_run = unit.combat_skillkit_generation_runs.get(run["run_id"])
    acceptance_audits = [
        audit for audit in persisted_run.audits
        if audit.get("stage") == "v6_candidate_acceptance"
    ]
    assert len(acceptance_audits) == 2
    assert [audit["acceptance_kind"] for audit in acceptance_audits] == ["INITIAL", "INCREMENTAL"]
    assert all(audit["acceptance_status_after"] == "PARTIAL" for audit in acceptance_audits)


def test_concurrent_v6_submissions_for_the_same_scope_have_one_winner(tmp_path):
    service, source, _app, run = _candidate_acceptance_scenario(tmp_path)
    payload = {
        "expected_draft_revision": source.revision,
        "selection": _support_acceptance_selection(),
    }

    def submit():
        try:
            service.apply_v6_candidate(run["run_id"], payload)
        except WebApplicationError as error:
            return error.status_code
        return 200

    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(submit) for _ in range(2)]
        statuses = sorted(future.result(timeout=20) for future in futures)

    assert statuses == [200, 409]
    with PersistenceUnitOfWork(service.database_path) as unit:
        draft = unit.combat_skillkit_drafts.get(source.draft_id)
        persisted_run = unit.combat_skillkit_generation_runs.get(run["run_id"])
    assert draft.revision == source.revision + 1
    assert sum(
        audit.get("stage") == "v6_candidate_acceptance"
        for audit in persisted_run.audits
    ) == 1


def test_v6_candidate_acceptance_rolls_back_draft_when_run_audit_write_fails(
    tmp_path,
    monkeypatch,
):
    service, source, app, run = _candidate_acceptance_scenario(tmp_path)
    original_update = CombatSkillKitGenerationRunRepository.update

    def fail_acceptance_audit(self, run_id, **changes):
        audits = changes.get("audits")
        if isinstance(audits, list) and any(
            isinstance(audit, dict)
            and audit.get("stage") == "v6_candidate_acceptance"
            for audit in audits
        ):
            raise PersistenceWriteConflictError("injected audit write failure")
        return original_update(self, run_id, **changes)

    monkeypatch.setattr(
        CombatSkillKitGenerationRunRepository,
        "update",
        fail_acceptance_audit,
    )
    with TestClient(app, client=("127.0.0.1", 50000)) as client:
        response = client.post(
            _acceptance_url(run["run_id"]),
            json={
                "expected_draft_revision": source.revision,
                "selection": _support_acceptance_selection(),
            },
        )

    assert response.status_code == 409, response.text
    with PersistenceUnitOfWork(service.database_path) as unit:
        draft = unit.combat_skillkit_drafts.get(source.draft_id)
        persisted_run = unit.combat_skillkit_generation_runs.get(run["run_id"])

    assert draft.revision == source.revision
    assert draft.payload == source.payload
    assert not any(
        audit.get("stage") == "v6_candidate_acceptance"
        for audit in persisted_run.audits
    )


def test_v6_candidate_acceptance_waits_for_writer_before_checking_draft_revision(
    tmp_path,
    monkeypatch,
):
    service, source, app, run = _candidate_acceptance_scenario(tmp_path)
    expected_revision = source.revision
    begin_attempted = threading.Event()
    candidate_context_loaded = threading.Event()
    continue_candidate_apply = threading.Event()
    apply_is_active = contextvars.ContextVar("candidate_apply_is_active", default=False)
    transaction_modes = []
    original_begin = PersistenceUnitOfWork.begin
    original_apply = service.apply_v6_candidate
    original_context = combat_designer_module._v6_candidate_review_context

    def tracked_apply(run_id, payload):
        token = apply_is_active.set(True)
        try:
            return original_apply(run_id, payload)
        finally:
            apply_is_active.reset(token)

    def observe_immediate_begin(self, *, mode=None):
        if apply_is_active.get() and self.database_path == service.database_path:
            transaction_modes.append(mode)
            begin_attempted.set()
        return original_begin(self, mode=mode)

    def pause_after_candidate_context(unit, current_run):
        context = original_context(unit, current_run)
        if apply_is_active.get():
            candidate_context_loaded.set()
            assert continue_candidate_apply.wait(timeout=10)
        return context

    monkeypatch.setattr(PersistenceUnitOfWork, "begin", observe_immediate_begin)
    monkeypatch.setattr(service, "apply_v6_candidate", tracked_apply)
    monkeypatch.setattr(
        combat_designer_module,
        "_v6_candidate_review_context",
        pause_after_candidate_context,
    )

    reservation = None
    try:
        with TestClient(app, client=("127.0.0.1", 50000)) as client, ThreadPoolExecutor(max_workers=1) as executor:
            reservation = PersistenceUnitOfWork(
                service.database_path,
                transaction_mode="IMMEDIATE",
            )
            current = reservation.combat_skillkit_drafts.get(source.draft_id)
            externally_edited = copy.deepcopy(current.payload)
            externally_edited["creative_brief"] = "等待候选审核期间保存的用户修改。"
            response_future = executor.submit(
                client.post,
                _acceptance_url(run["run_id"]),
                json={
                    "expected_draft_revision": expected_revision,
                    "selection": _support_acceptance_selection(),
                },
            )
            assert begin_attempted.wait(timeout=5)
            if transaction_modes[-1] != "IMMEDIATE":
                assert candidate_context_loaded.wait(timeout=5)

            reservation.combat_skillkit_drafts.update(
                source.draft_id,
                current.revision,
                payload=externally_edited,
                source_fingerprint=current.source_fingerprint,
            )
            reservation.commit()
            continue_candidate_apply.set()
            response = response_future.result(timeout=10)

    finally:
        continue_candidate_apply.set()
        if reservation is not None:
            reservation.rollback()
            reservation.connection.close()

    assert transaction_modes == ["IMMEDIATE"]
    assert response.status_code == 409, response.text
    with PersistenceUnitOfWork(service.database_path) as unit:
        draft = unit.combat_skillkit_drafts.get(source.draft_id)
        persisted_run = unit.combat_skillkit_generation_runs.get(run["run_id"])

    assert draft.revision == source.revision + 1
    assert draft.payload["creative_brief"] == externally_edited["creative_brief"]
    assert not any(
        audit.get("stage") == "v6_candidate_acceptance"
        for audit in persisted_run.audits
    )
