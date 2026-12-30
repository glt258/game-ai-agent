"""Exercise the Studio skill-generation transport and failure projections offline."""

import json
from dataclasses import replace
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from test_combat_designer_staged_generation import (
    BRIEF,
    FakeProvider,
    _concept_v2,
    _create_running_transport_budget_run,
    _create_v6_input_draft,
    _generation_failure_summary_run,
    _integrated_numeric_proposal,
    _mechanics_v2,
    _poll,
    _service,
    _start_v6,
)

from agents import reliability
from agents.live_llm import LiveLLMAdapter
from agents.provider_protocol import ProviderClientError
from persistence import PersistenceUnitOfWork
from web.app import create_app
from web.services.combat_designer import _generation_failure_summary, _matching_skill_checkpoint


class TimedProvider(FakeProvider):
    """Advance the adapter and deadline clocks together, including time spent on failed sends."""

    def __init__(self, *, delay, timeout_kind="READ_TIMEOUT", fail_once=False):
        concept = _concept_v2()
        mechanics = _mechanics_v2()
        proposals = (
            concept, mechanics,
            _integrated_numeric_proposal(concept, mechanics),
            _integrated_numeric_proposal(concept, mechanics, balance_adjustment=Decimal("10")),
        )
        super().__init__([(item.model_dump_json(), "stop") for item in proposals])
        self.elapsed = 0.0
        self.delay = delay
        self.timeout_kind = timeout_kind
        self.fail_once = fail_once
        self.mechanic_sends = 0

    def complete(self, **request):
        if request["response_contract"].name == "combat_skillkit_mechanic_intent_ir_v1":
            self.mechanic_sends += 1
            limit = request["timeout_seconds"]
            self.elapsed += min(limit, self.delay)
            if self.delay >= limit or (self.fail_once and self.mechanic_sends == 1):
                self.requests.append(request)
                raise ProviderClientError("timeout", retryable=True, timeout_kind=self.timeout_kind)
        return super().complete(**request)


def _timed_service(tmp_path, monkeypatch, provider):
    service, _ = _service(tmp_path, provider)
    deadline = reliability.OperationDeadline

    def now():
        return provider.elapsed

    monkeypatch.setattr(reliability, "OperationDeadline", lambda seconds: deadline(seconds, monotonic=now))
    service.model_factory = lambda _: LiveLLMAdapter(
        provider, provider="deepseek", model="deepseek-flash", monotonic=now, max_retries=0,
    )
    return service


def test_slow_v6_mechanics_finishes_once_with_enough_time_for_all_four_stages(tmp_path, monkeypatch):
    # This completion arrives after the old three-minute cutoff.
    provider = TimedProvider(delay=210)
    service = _timed_service(tmp_path, monkeypatch, provider)
    draft = _create_v6_input_draft(service)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        started = _start_v6(client, draft.draft_id, draft.revision)
        run = _poll(client, started["run_id"])
    assert run["status"] == "SUCCEEDED", run.get("error")
    assert provider.mechanic_sends == 1
    assert [request["timeout_seconds"] for request in provider.requests] == [180.0, 300.0, 300.0, 300.0]
    assert run["provider_transport_budget"]["used"] == 4
    assert run["provider_transport_budget"]["remaining"] == 2
    assert run["stage_status"]["numeric_constellations"] == "SUCCEEDED"
    with PersistenceUnitOfWork(service.database_path) as unit:
        assert unit.combat_skillkit_drafts.get(draft.draft_id) == draft


def test_regenerate_after_timeout_starts_fresh_budget_and_replays_neither_run(tmp_path, monkeypatch):
    provider = TimedProvider(delay=12, fail_once=True)
    # Regeneration starts at the concept again. The first failed mechanics
    # request consumes no queued response, leaving the whole second set intact.
    provider.responses.insert(0, (_concept_v2().model_dump_json(), "stop"))
    service = _timed_service(tmp_path, monkeypatch, provider)
    draft = _create_v6_input_draft(service)
    url = "/api/combat-designer/ai/generation-runs"
    payload = {
        "character_id": draft.character_id,
        "brief": BRIEF,
        "scope": ["all"],
        "workflow_mode": "product_workbench_vnext",
        "generation_contract": "combat_designer_v6_unified",
        "authoring_draft_id": draft.draft_id,
        "authoring_draft_revision": draft.revision,
    }
    original = {**payload, "client_request_id": "a" * 32}
    regenerate = {**payload, "client_request_id": "b" * 32}
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        first = client.post(url, json=original)
        assert first.status_code == 202, first.text
        original_id = first.json()["run_id"]
        assert original_id == original["client_request_id"]
        failed = _poll(client, original_id)
        assert failed["status"] == "FAILED"
        assert failed["current_stage"] == "skill_mechanics"
        assert failed["error"]["reason_code"] == "PROVIDER_TIMEOUT"
        assert failed["provider_transport_budget"]["used"] == 2
        assert failed["provider_transport_budget"]["remaining"] == 4
        with PersistenceUnitOfWork(service.database_path) as unit:
            failed_record = unit.combat_skillkit_generation_runs.get(original_id)

        replay = client.post(url, json=original)
        assert replay.status_code == 202, replay.text
        assert replay.json()["run_id"] == original_id
        assert replay.json()["status"] == "FAILED"
        assert len(provider.requests) == 2

        new_run = client.post(url, json=regenerate)
        assert new_run.status_code == 202, new_run.text
        accepted = new_run.json()
        assert accepted["run_id"] == regenerate["client_request_id"]
        assert accepted["provider_transport_budget"]["limit"] == 6
        assert accepted["provider_transport_budget"]["used"] == 0
        assert accepted["provider_transport_budget"]["remaining"] == 6
        completed = _poll(client, accepted["run_id"])
        assert completed["status"] == "SUCCEEDED", completed.get("error")
        assert completed["resume_count"] == 0
        assert completed["input_authoring_draft"] == failed["input_authoring_draft"]
        assert completed["provider_transport_budget"]["used"] == 4
        assert completed["provider_transport_budget"]["remaining"] == 2
        assert client.post(url, json=regenerate).json()["run_id"] == accepted["run_id"]
        assert client.get(f"{url}/{original_id}").json()["provider_transport_budget"] == failed["provider_transport_budget"]
    assert len(provider.requests) == 6
    assert [request["response_contract"].name for request in provider.requests[:4]] == [
        "combat_skillkit_concept_ir_v2", "combat_skillkit_mechanic_intent_ir_v1",
        "combat_skillkit_concept_ir_v2", "combat_skillkit_mechanic_intent_ir_v1",
    ]
    with PersistenceUnitOfWork(service.database_path) as unit:
        runs = unit.combat_skillkit_generation_runs.list_for_character(draft.character_id)
        assert {run.run_id for run in runs} == {original_id, accepted["run_id"]}
        assert unit.combat_skillkit_generation_runs.get(original_id) == failed_record
        assert unit.combat_skillkit_drafts.get(draft.draft_id) == draft


@pytest.mark.parametrize(("delay", "timeout_kind", "exception"), [
    (310, "READ_TIMEOUT", "ModelDeadlineExceededError"),
    (12, "READ_TIMEOUT", "ModelTimeoutError"),
    (12, "PROVIDER_TIMEOUT", "ModelTimeoutError"),
    (12, None, "ModelTimeoutError"),
])
def test_timed_out_mechanics_preserves_progress_and_only_resumes_on_request(
    tmp_path, monkeypatch, delay, timeout_kind, exception,
):
    provider = TimedProvider(delay=delay, timeout_kind=timeout_kind, fail_once=True)
    service = _timed_service(tmp_path, monkeypatch, provider)
    draft = _create_v6_input_draft(service)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        run_id = _start_v6(client, draft.draft_id, draft.revision)["run_id"]
        url = f"/api/combat-designer/ai/generation-runs/{run_id}"
        failed = _poll(client, run_id)
        assert failed["status"] == "FAILED"
        assert failed["stage_status"]["core_concept"] == "SUCCEEDED"
        assert failed["stage_status"]["skill_mechanics"] == "FAILED"
        assert failed["stage_status"]["numeric_constellations"] == "NOT_STARTED"
        assert failed["final_kit"] is None
        assert failed["error"]["reason_code"] == "PROVIDER_TIMEOUT"
        assert "超时" in failed["error"]["message"]
        details = failed["error"]["details"]
        assert details["exception_type"] == exception
        assert details["attempt_count"] == 1 and details["retry_count"] == 0
        assert details["request_elapsed_ms"] == min(300, delay) * 1000
        assert failed["provider_transport_budget"]["used"] == 2
        assert failed["provider_transport_budget"]["state_unknown"] == 1
        assert failed["provider_transport_budget"]["remaining"] == 4
        summary = failed["failure_summary"]
        assert summary["category"] == "PROVIDER_TIMEOUT"
        assert summary["next_action"]["kind"] == "CHECK_PROVIDER_STATUS"
        assert summary["impact"]["draft_write_status"] == "NOT_WRITTEN"
        assert "超时" in summary["reason"]
        assert client.get(url).json()["failure_summary"] == summary
        assert provider.mechanic_sends == 1 and len(provider.requests) == 2
        with PersistenceUnitOfWork(service.database_path) as unit:
            assert unit.combat_skillkit_drafts.get(draft.draft_id) == draft
            stored = unit.combat_skillkit_generation_runs.get(run_id)
            assert stored.error["reason_code"] == "PROVIDER_TIMEOUT"

        provider.delay = 1
        assert failed["resume_available"] is True
        assert client.post(f"{url}/resume").status_code == 202
        resumed = _poll(client, run_id)
        assert resumed["status"] == "SUCCEEDED", resumed.get("error")
        assert resumed["resume_count"] == 1
        assert provider.mechanic_sends == 2
        assert len(provider.requests) == 5
        assert resumed["core_proposal"] == failed["core_proposal"]
        assert resumed["provider_transport_budget"]["used"] == 5


def test_full_run_after_two_deadlines_can_finish_on_the_last_three_requests(tmp_path, monkeypatch):
    provider = TimedProvider(delay=310)
    service = _timed_service(tmp_path, monkeypatch, provider)
    draft = _create_v6_input_draft(service)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        run_id = _start_v6(client, draft.draft_id, draft.revision)["run_id"]
        url = f"/api/combat-designer/ai/generation-runs/{run_id}"
        first = _poll(client, run_id)
        assert first["status"] == "FAILED"
        assert client.post(url + "/resume").status_code == 202
        second = _poll(client, run_id)
        assert second["status"] == "FAILED"
        assert second["provider_transport_budget"]["remaining"] == 3
        assert second["provider_transport_budget"]["state_unknown"] == 2
        assert len(provider.requests) == 3 and provider.mechanic_sends == 2
        assert second["resume_available"]
        provider.delay = 1
        assert client.post(url + "/resume", json={"expected_revision": first["revision"]}).status_code == 409
        assert len(provider.requests) == 3
        assert client.post(url + "/resume", json={"expected_revision": second["revision"]}).status_code == 202
        completed = _poll(client, run_id)
        assert completed["status"] == "SUCCEEDED", completed["error"]
        assert completed["core_proposal"] == first["core_proposal"]
        assert completed["provider_transport_budget"]["remaining"] == 0
        assert completed["provider_transport_budget"]["state_unknown"] == 2
        assert len(provider.requests) == 6 and provider.mechanic_sends == 3


def test_reuse_is_explicit_revision_bound_and_keeps_both_histories(tmp_path, monkeypatch):
    """A different concept with identical inputs must never be mixed into a fresh run."""
    provider = TimedProvider(delay=1)
    service = _timed_service(tmp_path, monkeypatch, provider)
    draft = _create_v6_input_draft(service)
    concept, _, initial, calibration = provider.responses
    invalid = json.loads(initial[0])
    invalid["values"][0]["target_id"] = "unrelated_target"
    provider.responses[2:] = [(json.dumps(invalid), "stop")]
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        source_id = _start_v6(client, draft.draft_id, draft.revision)["run_id"]
        source = _poll(client, source_id)
        assert source["current_stage"] == "initial_numeric_design" and source["status"] == "FAILED"
        assert len(provider.requests) == 3
        other = json.loads(concept[0])
        other["core_mechanic"]["name"] = "Alternate concept"
        provider.responses[:] = [(json.dumps(other), "stop"), initial, calibration]
        provider.delay = 310
        run_id = _start_v6(client, draft.draft_id, draft.revision)["run_id"]
        failed = _poll(client, run_id)
        assert failed["core_proposal"] == other and failed["skill_proposal"] is None
        assert failed["reusable_skills"]["run_id"] == source_id
        assert failed["reusable_skills"]["concept_name"] == source["core_proposal"]["core_mechanic"]["name"]
        with PersistenceUnitOfWork(service.database_path) as unit:
            attempt = unit.combat_skillkit_generation_runs.get(run_id)
            for changed in (
                replace(attempt, brief=attempt.brief + " different"),
                replace(attempt, source_fingerprint="new-version"),
                replace(attempt, model="different-model"),
                replace(attempt, character_context={**attempt.character_context, "changed": True}),
                replace(attempt, status="INTERRUPTED_UNKNOWN"),
            ):
                assert _matching_skill_checkpoint(unit, changed) is None
        url = f"/api/combat-designer/ai/generation-runs/{run_id}/resume"
        request = {"expected_revision": failed["revision"], "reuse_skills": {
            "run_id": source_id, "revision": source["revision"],
        }}
        stale = {**request, "reuse_skills": {"run_id": source_id, "revision": source["revision"] - 1}}
        assert client.post(url, json=stale).status_code == 409
        with monkeypatch.context() as patch:
            def unavailable(*args, **kwargs):
                raise RuntimeError("test executor closed")

            patch.setattr(service, "_submit_generation_worker", unavailable)
            assert client.post(url, json=request).status_code == 503
        rolled_back = service.get_ai_generation_run(run_id)
        for key in ("status", "core_proposal", "skill_proposal", "stage_status", "audits", "provider_transport_budget"):
            assert rolled_back[key] == failed[key]
        assert len(provider.requests) == 5
        request["expected_revision"] = rolled_back["revision"]
        assert client.post(url, json=request).status_code == 202
        final = _poll(client, run_id)
        assert final["status"] == "SUCCEEDED", final.get("error")
        assert final["skill_proposal"] == source["skill_proposal"]
        assert final["core_proposal"] == source["core_proposal"]
        assert "previous_core_proposal" not in json.dumps(final)
        assert final["provider_transport_budget"]["remaining"] == 2
        assert len(provider.requests) == 7 and provider.mechanic_sends == 2
        assert service.get_ai_generation_run(source_id) == source
        with PersistenceUnitOfWork(service.database_path) as unit:
            assert unit.combat_skillkit_drafts.get(draft.draft_id) == draft
            saved = unit.combat_skillkit_generation_runs.get(run_id)
            assert any(a.get("previous_core_proposal") == other for a in saved.audits)


def test_old_deadline_is_explained_on_read_without_rewriting_history(tmp_path):
    provider = FakeProvider([])
    service, _ = _service(tmp_path, provider)

    run_id = "old-deadline"
    _create_running_transport_budget_run(service, run_id)
    error = {
        "code": "COMBAT_SKILLKIT_AI_FAILED", "stage": "skill_mechanics",
        "reason_code": "PROVIDER_REQUEST_FAILED", "message": "历史通用提示",
        "details": {
            "exception_type": "ModelDeadlineExceededError", "reason_code": "PROVIDER_REQUEST_FAILED",
            "failure_category": "provider", "request_elapsed_ms": 91047.0,
            "attempt_count": 3, "retry_count": 2, "provider_call_status": "FAILED",
        },
    }
    with PersistenceUnitOfWork(service.database_path) as unit:
        unit.combat_skillkit_generation_runs.update(
            run_id, status="FAILED", current_stage="skill_mechanics", error=error,
        )
        before = unit.combat_skillkit_generation_runs.get(run_id)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        result = client.get(f"/api/combat-designer/ai/generation-runs/{run_id}").json()
    assert result["error"]["reason_code"] == "PROVIDER_TIMEOUT"
    assert result["error"]["details"]["reason_code"] == "PROVIDER_TIMEOUT"
    assert result["error"]["details"]["provider_call_status"] == "UNKNOWN"
    assert "超时" in result["error"]["message"]
    summary = result["failure_summary"]
    assert summary["category"] == summary["diagnostics"]["reason_code"] == "PROVIDER_TIMEOUT"
    assert "91 秒" in summary["reason"] and "3 次" in summary["reason"]
    assert summary["next_action"]["kind"] == "CHECK_PROVIDER_STATUS"
    assert "没有自动重试" not in json.dumps(result["error"], ensure_ascii=False)
    assert not provider.requests
    with PersistenceUnitOfWork(service.database_path) as unit:
        assert unit.combat_skillkit_generation_runs.get(run_id) == before


def test_timeout_warning_counts_unstarted_initial_numbers_on_older_runs():
    run = _generation_failure_summary_run(
        error={
            "code": "COMBAT_SKILLKIT_AI_FAILED", "stage": "skill_mechanics",
            "reason_code": "PROVIDER_REQUEST_FAILED",
            "details": {"exception_type": "ModelDeadlineExceededError"},
        },
        audits=[{
            "stage": "provider_transport_budget", "schema_version": "combat-provider-transport-budget/1.0",
            "attempts": [{"state": "RESPONSE_RECEIVED"}] * 2 + [{"state": "UNKNOWN"}] * 3,
        }],
    )
    # Historical stage_status lacks this key until after mechanics succeeds.
    run.stage_status.pop("initial_numeric_design")
    summary = _generation_failure_summary(
        run, effective_status="FAILED", status_evidence={"source": "DATABASE"}, resume_available=True,
    )
    assert summary["category"] == "PROVIDER_TIMEOUT"
    assert "还可请求 1 次" in summary["next_action"]["text"]
    assert "至少需要 3 次" in summary["next_action"]["text"]
    assert summary["next_action"]["kind"] == "REVIEW_BEFORE_NEW_RUN"
    assert summary["next_action"]["provider_call_may_occur"] is False


@pytest.mark.parametrize("during_repair", [False, True])
def test_gateway_timeout_stops_replay_and_identifies_the_failed_attempt(tmp_path, during_repair):
    class GatewayTimeout(FakeProvider):
        def complete(self, **request):
            if self.responses:
                return super().complete(**request)
            self.requests.append(request)
            raise ProviderClientError("unavailable", retryable=True, status_code=504)

    responses = [(_concept_v2().model_dump_json(), "stop")]
    if during_repair:
        # A successful HTTP response with missing fields is eligible for one
        # structural repair. Its 200 must not mask the repair request's 504.
        incomplete = _mechanics_v2().model_dump(mode="json")
        incomplete["skills"].pop("support")
        responses.append((json.dumps(incomplete), "stop"))
    provider = GatewayTimeout(responses)
    service, _ = _service(tmp_path, provider)
    draft = _create_v6_input_draft(service)
    with TestClient(create_app(database_path=service.database_path, combat_designer_service=service)) as client:
        started = _start_v6(client, draft.draft_id, draft.revision)
        run = _poll(client, started["run_id"])
    assert run["status"] == "FAILED"
    assert len(provider.requests) == (3 if during_repair else 2)
    summary = run["failure_summary"]
    assert summary["category"] == "PROVIDER_TIMEOUT"
    assert summary["diagnostics"]["provider_http_status"] == 504
    assert summary["next_action"]["kind"] == "CHECK_PROVIDER_STATUS"
    assert "超时" in run["error"]["message"]
    if during_repair:
        assert "自动纠错" in summary["reason"]
        assert summary["affected_fields"]
        # Schema failures keep the original HTTP receipt on the stage audit.
        receipts = [a for a in run["audits"] if a["stage"] == "skill_mechanics"]
        assert [(a["attempt_kind"], a["provider_http_status"]) for a in receipts] == [
            ("INITIAL_GENERATION", 200), ("AI_REPAIR", 504),
        ]
        assert run["error"]["details"]["repair_failure"]["reason_code"] == "PROVIDER_TIMEOUT"
        assert "仍未通过严格校验" not in summary["repair"]["text"]
    with PersistenceUnitOfWork(service.database_path) as unit:
        assert unit.combat_skillkit_drafts.get(draft.draft_id) == draft
