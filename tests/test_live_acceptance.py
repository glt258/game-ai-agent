from __future__ import annotations

import time
from pathlib import Path
from threading import Event
from typing import Any

import pytest
from fastapi.testclient import TestClient

from agents import (
    AgentPrompt,
    ConversationMessage,
    LiveLLMAdapter,
    ModelUsage,
    NpcCharacterView,
    NpcRuntimeView,
    ProviderCompletion,
)
from agents.errors import ModelAuthenticationError
from agents.provider_protocol import ProviderClientError
from agents.reliability import ProviderAttemptAuditError, provider_attempt_observer
from persistence import PersistenceUnitOfWork
from web.app import create_app
from web.errors import WebApplicationError
from web.schemas.characters import CharacterGenerationRequestDTO
from web.services.character_generation_v2_production import (
    PreparedCharacterGenerationJob,
    build_character_generation_v2_application,
)
from web.services.live_acceptance import LiveAcceptanceApplication, request_fingerprint
from web.services.live_jobs import LiveJobRegistry

_CONFIRMATION = "I_CONFIRM_ONE_LIVE_ROLE_GENERATION"


class _FakeProviderClient:
    def __init__(self, *, usage: ModelUsage | None = None) -> None:
        self.calls = 0
        self.usage = usage

    def complete(self, **_request: Any) -> ProviderCompletion:
        self.calls += 1
        return ProviderCompletion(
            text="{}",
            usage=self.usage,
            request_id="fake-request-17",
            finish_reason="stop",
        )


def _planner_prompt() -> AgentPrompt:
    return AgentPrompt(
        system_contract="Return a Planner proposal JSON object.",
        character=NpcCharacterView(
            character_id="acceptance_fixture_character",
            display_name="Acceptance fixture",
            occupation="synthetic test subject",
            surface_traits=(),
            values=(),
            knowledge_style="bounded",
            speech_style="plain",
            communication_habits=(),
            default_information_behavior="state only supplied data",
            public_address="Acceptance fixture",
        ),
        runtime=NpcRuntimeView(
            story_id="acceptance_fixture_story",
            story_title="Acceptance fixture",
            participation_role=None,
            active_case_ids=(),
            active_incident_ids=(),
        ),
        messages=(ConversationMessage("user", "Return one proposal object."),),
        available_tools=(),
        session_id="acceptance_fixture_session",
        turn_number=1,
        response_format="character_planner_proposal",
        invocation_purpose="character_planner_v1",
    )


def _test_app(
    tmp_path: Path,
    *,
    enabled: bool = True,
    usage: ModelUsage | None = ModelUsage(17, 5, 22),
    ttl_seconds: float = 2.0,
):
    provider_client = _FakeProviderClient(usage=usage)
    adapter = LiveLLMAdapter(
        provider_client,
        provider="deepseek",
        model="deepseek-flash",
        max_retries=0,
    )
    generation = build_character_generation_v2_application(generation_mode="offline")

    def prepare(_payload: CharacterGenerationRequestDTO) -> PreparedCharacterGenerationJob:
        def work() -> dict[str, bool]:
            adapter.generate(_planner_prompt())
            return {"synthetic_result": True}

        return PreparedCharacterGenerationJob(
            provider="deepseek",
            model="deepseek-flash",
            work=work,
        )

    generation.prepare_live_job = prepare
    registry = LiveJobRegistry(
        max_workers=1,
        max_in_flight=1,
        timeout_seconds=3.0,
        ttl_seconds=ttl_seconds,
    )
    app = create_app(
        generation_service=generation,
        live_job_registry=registry,
        live_acceptance_enabled=enabled,
        database_path=tmp_path / "studio.db",
    )
    return app, provider_client, registry


def _submit_body(brief: str = "synthetic acceptance brief") -> dict[str, object]:
    return {
        "mode": "live",
        "confirmation": _CONFIRMATION,
        "request": {"brief": brief},
    }


def _wait_for_terminal(client: TestClient, acceptance_run_id: str) -> dict[str, object]:
    for _ in range(150):
        response = client.get(f"/api/dev/live-acceptance/runs/{acceptance_run_id}")
        assert response.status_code == 200
        body = response.json()
        if body["status"] in {"SUCCEEDED", "FAILED", "UNKNOWN"}:
            return body
        time.sleep(0.01)
    raise AssertionError("acceptance task did not reach a terminal or diagnostic state")


def test_acceptance_requires_backend_flag_and_explicit_live_confirmation(tmp_path: Path) -> None:
    app, provider_client, _registry = _test_app(tmp_path, enabled=False)

    with TestClient(app, base_url="http://127.0.0.1") as client:
        denied_reservation = client.post("/api/dev/live-acceptance/runs")
        assert denied_reservation.status_code == 403
        assert denied_reservation.json()["error"]["code"] == "LIVE_ACCEPTANCE_DISABLED"
        assert provider_client.calls == 0


def test_acceptance_rejects_missing_confirmation_and_nonlocal_clients(tmp_path: Path) -> None:
    app, provider_client, _registry = _test_app(tmp_path)
    with TestClient(
        app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)
    ) as local_client:
        run_id = local_client.post("/api/dev/live-acceptance/runs").json()[
            "acceptance_run_id"
        ]
        invalid_confirmation = local_client.post(
            f"/api/dev/live-acceptance/runs/{run_id}/submit",
            json={"mode": "live", "confirmation": "", "request": {"brief": "x"}},
        )
        assert invalid_confirmation.status_code == 422
        assert provider_client.calls == 0

    with TestClient(
        app, base_url="http://example.com", client=("192.0.2.5", 50000)
    ) as remote_client:
        remote = remote_client.post("/api/dev/live-acceptance/runs")
        assert remote.status_code == 403
        assert remote.json()["error"]["code"] == "LIVE_ACCEPTANCE_LOCAL_ONLY"
        assert provider_client.calls == 0


def test_lost_submit_response_recovers_by_run_id_without_duplicate_provider_call(
    tmp_path: Path,
) -> None:
    app, provider_client, _registry = _test_app(tmp_path)
    db_path = tmp_path / "studio.db"

    class _DropSubmitResponse:
        def __init__(self, inner) -> None:
            self.inner = inner
            self.dropped = False

        async def __call__(self, scope, receive, send) -> None:
            drop = (
                scope["type"] == "http"
                and scope["method"] == "POST"
                and scope["path"].endswith("/submit")
                and not self.dropped
            )

            async def maybe_disconnect(message) -> None:
                if drop and message["type"] == "http.response.start":
                    self.dropped = True
                    raise OSError("synthetic client disconnect before response")
                await send(message)

            await self.inner(scope, receive, maybe_disconnect)

    with TestClient(
        _DropSubmitResponse(app),
        base_url="http://127.0.0.1",
        client=("127.0.0.1", 50000),
        raise_server_exceptions=False,
    ) as client:
        reserved = client.post("/api/dev/live-acceptance/runs")
        assert reserved.status_code == 201
        acceptance_run_id = reserved.json()["acceptance_run_id"]
        lost_response = client.post(
            f"/api/dev/live-acceptance/runs/{acceptance_run_id}/submit",
            json=_submit_body("private brief marker: do not persist"),
        )
        assert lost_response.status_code != 202

        recovered = _wait_for_terminal(client, acceptance_run_id)
        assert recovered["status"] == "SUCCEEDED"
        assert recovered["job_id"]
        assert recovered["provider"] == "deepseek"
        assert recovered["model"] == "deepseek-flash"
        assert recovered["provider_attempt_count"] == 1
        assert recovered["invocation_count"] == 1
        assert recovered["attempts"][0]["response_contract"] == "character_planner_proposal"
        assert recovered["attempts"][0]["status"] == "RESPONSE_RECEIVED"
        assert recovered["attempts"][0]["input_tokens"] == 17

        duplicate = client.post(
            f"/api/dev/live-acceptance/runs/{acceptance_run_id}/submit",
            json=_submit_body("private brief marker: do not persist"),
        )
        assert duplicate.status_code == 200
        assert duplicate.json()["job_id"] == recovered["job_id"]
        changed_request = client.post(
            f"/api/dev/live-acceptance/runs/{acceptance_run_id}/submit",
            json=_submit_body("different brief"),
        )
        assert changed_request.status_code == 409
        assert provider_client.calls == 1

    assert b"private brief marker" not in db_path.read_bytes()
    assert b"synthetic acceptance brief" not in db_path.read_bytes()


def test_missing_usage_remains_unknown_and_completed_run_survives_registry_ttl(
    tmp_path: Path, monkeypatch,
) -> None:
    app, provider_client, registry = _test_app(tmp_path, usage=None, ttl_seconds=0.1)
    now = 100.0
    monkeypatch.setattr(registry, "_clock", lambda: now)
    entered, release = Event(), Event()
    complete = provider_client.complete

    def delayed_response(**request):
        entered.set()
        assert release.wait(timeout=10)
        return complete(**request)

    monkeypatch.setattr(provider_client, "complete", delayed_response)
    with TestClient(
        app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)
    ) as client:
        acceptance_run_id = client.post("/api/dev/live-acceptance/runs").json()[
            "acceptance_run_id"
        ]
        submitted = client.post(
            f"/api/dev/live-acceptance/runs/{acceptance_run_id}/submit",
            json=_submit_body(),
        )
        try:
            assert submitted.status_code == 202
            assert entered.wait(timeout=5)
            get_job = registry.get

            def finish_after_snapshot(job_id):
                # Force the durable transition between the live and SQLite reads.
                snapshot = get_job(job_id)
                if not release.is_set():
                    assert snapshot.status == "RUNNING"
                    release.set()
                    registry._jobs[job_id].future.result(timeout=5)
                return snapshot

            monkeypatch.setattr(registry, "get", finish_after_snapshot)
            completed = client.get(f"/api/dev/live-acceptance/runs/{acceptance_run_id}").json()
            assert release.is_set()
        finally:
            release.set()
        assert completed["status"] == "SUCCEEDED"
        assert completed["diagnostic_state"] == "TRACKED"
        assert completed["result_available"] is True
        assert completed["usage_complete"] is False
        assert completed["known_input_tokens"] is None
        assert completed["known_total_tokens"] is None
        assert completed["attempts"][0]["input_tokens"] is None
        assert provider_client.calls == 1

        now += registry.ttl_seconds + 0.01
        after_expiry = client.get(
            f"/api/dev/live-acceptance/runs/{acceptance_run_id}"
        ).json()
        assert after_expiry["status"] == "SUCCEEDED"
        assert after_expiry["diagnostic_state"] == "TRACKED"
        assert after_expiry["result_available"] is False
        assert after_expiry["provider_attempt_count"] == 1


def test_model_response_failure_is_persisted_separately_from_provider_success(
    tmp_path: Path,
) -> None:
    from web.errors import WebApplicationError

    app, provider_client, _registry = _test_app(tmp_path)
    original_prepare = app.state.character_generation.prepare_live_job

    def prepare_with_planner_failure(payload: CharacterGenerationRequestDTO):
        prepared = original_prepare(payload)

        def work():
            prepared.work()
            raise WebApplicationError(
                "MODEL_RESPONSE_INVALID",
                "The synthetic Planner response failed strict validation.",
                status_code=502,
                stage="generation",
                retryable=False,
                details={"reason_code": "planner_response_contract_invalid"},
            )

        return PreparedCharacterGenerationJob(
            provider=prepared.provider,
            model=prepared.model,
            work=work,
        )

    app.state.character_generation.prepare_live_job = prepare_with_planner_failure
    with TestClient(
        app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)
    ) as client:
        run_id = client.post("/api/dev/live-acceptance/runs").json()[
            "acceptance_run_id"
        ]
        submitted = client.post(
            f"/api/dev/live-acceptance/runs/{run_id}/submit",
            json=_submit_body(),
        )
        assert submitted.status_code == 202
        failed = _wait_for_terminal(client, run_id)
        assert failed["status"] == "FAILED"
        assert failed["error_code"] == "MODEL_RESPONSE_INVALID"
        assert failed["reason_code"] == "planner_response_contract_invalid"
        assert failed["phase"] == "generation"
        assert failed["provider_attempt_count"] == 1
        assert failed["attempts"][0]["status"] == "RESPONSE_RECEIVED"
        assert provider_client.calls == 1


def test_state_persistence_failure_prevents_provider_work(tmp_path: Path) -> None:
    app, provider_client, _registry = _test_app(tmp_path)
    original = app.state.live_acceptance.on_job_state_change

    def fail_pending(acceptance_run_id: str, job_id: str):
        persist = original(acceptance_run_id, job_id)

        def callback(snapshot):
            if snapshot.status == "PENDING":
                raise RuntimeError("synthetic persistence fault")
            persist(snapshot)

        return callback

    app.state.live_acceptance.on_job_state_change = fail_pending
    with TestClient(
        app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)
    ) as client:
        acceptance_run_id = client.post("/api/dev/live-acceptance/runs").json()[
            "acceptance_run_id"
        ]
        response = client.post(
            f"/api/dev/live-acceptance/runs/{acceptance_run_id}/submit",
            json=_submit_body(),
        )
        assert response.status_code == 503
        assert provider_client.calls == 0
        status = client.get(
            f"/api/dev/live-acceptance/runs/{acceptance_run_id}"
        ).json()
        assert status["status"] == "FAILED"
        assert status["provider_attempt_count"] == 0


def test_terminal_persistence_failure_is_never_returned_as_success(tmp_path: Path) -> None:
    app, provider_client, _registry = _test_app(tmp_path)
    original = app.state.live_acceptance.on_job_state_change

    def fail_success(acceptance_run_id: str, job_id: str):
        persist = original(acceptance_run_id, job_id)

        def callback(snapshot):
            if snapshot.status == "SUCCEEDED":
                raise RuntimeError("synthetic terminal persistence fault")
            persist(snapshot)

        return callback

    app.state.live_acceptance.on_job_state_change = fail_success
    with TestClient(
        app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000)
    ) as client:
        run_id = client.post("/api/dev/live-acceptance/runs").json()[
            "acceptance_run_id"
        ]
        submitted = client.post(
            f"/api/dev/live-acceptance/runs/{run_id}/submit",
            json=_submit_body(),
        )
        assert submitted.status_code == 202
        status = _wait_for_terminal(client, run_id)
        assert status["status"] == "UNKNOWN"
        assert status["diagnostic_state"] == "RECORDING_ERROR"
        assert status["error_code"] == "LIVE_ACCEPTANCE_STATE_MISMATCH"
        assert status["result_available"] is False
        assert provider_client.calls == 1


def test_restart_marks_nonterminal_run_and_inflight_attempt_unknown(tmp_path: Path) -> None:
    database_path = tmp_path / "restart.db"
    application = LiveAcceptanceApplication(database_path)
    record = application.reserve()
    run_id = str(record["acceptance_run_id"])
    now = "2026-10-22T00:00:00.000+00:00"
    with PersistenceUnitOfWork(database_path) as unit:
        claimed = unit.live_acceptance.claim_submission(
            run_id,
            request_fingerprint="f" * 64,
            job_id="job-after-restart",
            provider="deepseek",
            model="deepseek-flash",
            submitted_at=now,
        )
        assert claimed
        unit.live_acceptance.update_job_state(
            run_id,
            "job-after-restart",
            status="PENDING",
            updated_at=now,
            phase="submission",
        )
        unit.live_acceptance.record_attempt_started(
            audit_id="attempt-after-restart",
            acceptance_run_id=run_id,
            invocation_id="invocation-after-restart",
            attempt_index=1,
            provider="deepseek",
            model="deepseek-flash",
            response_contract="character_planner_proposal",
            response_mode="json_object",
            invocation_purpose="character_planner_v1",
            started_at=now,
        )

    restarted = LiveAcceptanceApplication(database_path)
    restarted.recover_after_restart()
    restored = restarted.get(run_id)
    assert restored["status"] == "UNKNOWN"
    assert restored["error_code"] == "LIVE_ACCEPTANCE_STATE_LOST"
    assert restored["reason_code"] == "PROCESS_STATE_LOST"
    assert restored["attempts"][0]["status"] == "RESULT_UNKNOWN"
    assert restored["unknown_provider_attempt_count"] == 1


def test_only_one_acceptance_run_can_claim_live_capacity(tmp_path: Path) -> None:
    database_path = tmp_path / "single-active.db"
    application = LiveAcceptanceApplication(database_path)
    first = str(application.reserve()["acceptance_run_id"])
    second = str(application.reserve()["acceptance_run_id"])
    payload = CharacterGenerationRequestDTO(brief="synthetic brief")

    assert application.claim(
        first,
        request_fingerprint=request_fingerprint(payload),
        job_id="first-live-job",
        provider="deepseek",
        model="deepseek-flash",
    )
    with pytest.raises(WebApplicationError) as error:
        application.claim(
            second,
            request_fingerprint=request_fingerprint(payload),
            job_id="second-live-job",
            provider="deepseek",
            model="deepseek-flash",
        )
    assert error.value.code == "LIVE_ACCEPTANCE_BUSY"


def test_schema_v4_migrates_to_v7_without_dropping_existing_tables(tmp_path: Path) -> None:
    database_path = tmp_path / "migration.db"
    with PersistenceUnitOfWork(database_path) as unit:
        unit.connection.execute("DROP TABLE live_acceptance_attempts")
        unit.connection.execute("DROP TABLE live_acceptance_runs")
        unit.connection.execute(
            "UPDATE persistence_meta SET value = '4' WHERE key = 'schema_version'"
        )
        assert unit.schema_version == 4

    with PersistenceUnitOfWork(database_path) as migrated:
        assert migrated.schema_version == 11
        assert migrated.connection.execute(
            "SELECT COUNT(*) FROM characters"
        ).fetchone()[0] == 0
        table_names = {
            row[0]
            for row in migrated.connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
    assert "live_acceptance_runs" in table_names
    assert "live_acceptance_attempts" in table_names


def test_schema_v5_adds_diagnostic_storage_without_dropping_acceptance_data(
    tmp_path: Path,
) -> None:
    database_path = tmp_path / "migration-v5.db"
    with PersistenceUnitOfWork(database_path) as unit:
        unit.connection.execute(
            "ALTER TABLE live_acceptance_runs DROP COLUMN diagnostic_json"
        )
        unit.connection.execute(
            "UPDATE persistence_meta SET value = '5' WHERE key = 'schema_version'"
        )

    with PersistenceUnitOfWork(database_path) as migrated:
        assert migrated.schema_version == 11
        run_columns = {
            row[1]
            for row in migrated.connection.execute(
                "PRAGMA table_info(live_acceptance_runs)"
            )
        }
        assert "diagnostic_json" in run_columns


def test_acceptance_fingerprint_does_not_persist_request_text(tmp_path: Path) -> None:
    database_path = tmp_path / "fingerprint.db"
    application = LiveAcceptanceApplication(database_path)
    record = application.reserve()
    payload = CharacterGenerationRequestDTO(brief="brief must remain transient")
    assert application.claim(
        str(record["acceptance_run_id"]),
        request_fingerprint=request_fingerprint(payload),
        job_id="fingerprint-job",
        provider="deepseek",
        model="deepseek-flash",
    )
    assert "brief must remain transient" not in database_path.read_bytes().decode(
        "latin-1"
    )


def test_provider_attempt_audit_failure_stops_or_records_unknown_without_retry() -> None:
    client_before_call = _FakeProviderClient()
    adapter_before_call = LiveLLMAdapter(
        client_before_call,
        provider="deepseek",
        model="deepseek-flash",
    )

    class _StartFailure:
        def record_attempt_started(self, **_values) -> None:
            raise OSError("synthetic audit storage failure")

        def record_attempt_completed(self, **_values) -> None:
            raise AssertionError("completion must not follow a failed start record")

    with provider_attempt_observer(_StartFailure()), pytest.raises(
        ProviderAttemptAuditError
    ) as start_error:
        adapter_before_call.generate(_planner_prompt())
    assert start_error.value.reason_code == "ATTEMPT_START_NOT_PERSISTED"
    assert client_before_call.calls == 0

    client_after_call = _FakeProviderClient()
    adapter_after_call = LiveLLMAdapter(
        client_after_call,
        provider="deepseek",
        model="deepseek-flash",
    )

    class _CompletionFailure:
        def record_attempt_started(self, **_values) -> None:
            return None

        def record_attempt_completed(self, **_values) -> None:
            raise OSError("synthetic completion audit failure")

    with provider_attempt_observer(_CompletionFailure()), pytest.raises(
        ProviderAttemptAuditError
    ) as completion_error:
        adapter_after_call.generate(_planner_prompt())
    assert completion_error.value.reason_code == "ATTEMPT_COMPLETION_NOT_PERSISTED"
    assert client_after_call.calls == 1


def test_provider_failure_attempt_is_audited_without_exposing_raw_error() -> None:
    class _FailingClient:
        calls = 0

        def complete(self, **_request: Any) -> ProviderCompletion:
            self.calls += 1
            raise ProviderClientError("authentication", retryable=False, status_code=401)

    class _RecordingObserver:
        def __init__(self) -> None:
            self.started = []
            self.completed = []

        def record_attempt_started(self, **values) -> None:
            self.started.append(values)

        def record_attempt_completed(self, **values) -> None:
            self.completed.append(values)

    client = _FailingClient()
    observer = _RecordingObserver()
    adapter = LiveLLMAdapter(
        client,
        provider="deepseek",
        model="deepseek-flash",
        max_retries=0,
    )
    with provider_attempt_observer(observer), pytest.raises(ModelAuthenticationError):
        adapter.generate(_planner_prompt())

    assert client.calls == 1
    assert len(observer.started) == len(observer.completed) == 1
    assert observer.started[0]["response_contract"] == "character_planner_proposal"
    assert observer.completed[0]["outcome"] == "PROVIDER_ERROR"
    assert observer.completed[0]["error_category"] == "authentication"
    assert observer.completed[0]["http_status"] == 401

