"""Recovery must follow one business request across distinct execution IDs."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event, local
from types import SimpleNamespace

import pytest
from starlette.requests import Request
from test_character_generation_failover import (
    FALLBACK_ROUTE,
    PRIMARY_ROUTE,
    _build_live_application,
    _model_for,
)
from test_character_generation_performance import (
    _FailOnceModel,
    _live_api_application,
    _VirtualClock,
)

from web.errors import WebApplicationError
from web.routes import characters
from web.schemas.characters import CharacterGenerationRequestDTO
from web.services.live_jobs import LiveJobRegistry


def _payload(request_id=None):
    return CharacterGenerationRequestDTO(brief="设计一名测试角色。", request_id=request_id)


def _finished(registry, job_id):
    future = registry._jobs[job_id].future
    assert future is not None
    future.result(timeout=30)
    return registry.get(job_id)


def _request(service, registry=None):
    state = SimpleNamespace(character_generation=service, live_jobs=registry)
    return Request({"type": "http", "app": SimpleNamespace(state=state)})


@pytest.mark.parametrize("request_id", [None, "business"])
@pytest.mark.parametrize("job_id", [None, "execution"])
def test_checkpoint_identity_through_resume(tmp_path, request_id, job_id):
    model = _FailOnceModel("character_planner_proposal")
    service, app, registry = _live_api_application(tmp_path, model)
    request = Request({"type": "http", "app": app})
    try:
        source = service.submit_live_job(_payload(request_id), registry, job_id=job_id)
        failed = _finished(registry, source.job_id)
        assert failed.status == "FAILED" and model.failed
        assert len(service.checkpoint_store) == 1
        assert job_id is None or failed.job_id == job_id
        status = characters.get_generation_job(failed.job_id, request)
        assert status.resume_available and status.resume_stage == "planner"
        assert failed.request_id and failed.request_id != failed.job_id
        assert request_id is None or failed.request_id == request_id
        checkpoint = service.checkpoint_store.get(failed.request_id)
        assert checkpoint.request_metadata["request_id"] == failed.request_id
        resumed = characters.resume_generation_job(failed.job_id, request)
        done = _finished(registry, resumed.job_id)
        assert done.status == "SUCCEEDED" and done.job_id != failed.job_id
        assert done.request_id == done.result.request.request_id == failed.request_id
        assert service.checkpoint_store.get(failed.request_id) is None
        assert not characters.get_generation_job(source.job_id, request).resume_available
    finally:
        registry.shutdown()


def test_generated_identity_reaches_confirmation_and_result():
    service, models, _ = _build_live_application(
        primary_failures={"character_concept_selection": "reasoning"},
        mode="confirm",
    )
    registry = LiveJobRegistry(max_workers=1)
    request = _request(service, registry)
    try:
        source = characters.submit_generation_job(_payload(), request)
        failed = _finished(registry, source.job_id)
        assert failed.status == "FAILED" and failed.error.code == "FALLBACK_CONFIRMATION_REQUIRED"
        assert failed.request_id == failed.error.details["pending_failover_request_id"]
        pending = service.failover_confirmation_store.get(failed.request_id)
        assert pending.request_metadata["request_id"] == failed.request_id
        assert characters.get_generation_job(source.job_id, request).fallback_confirmation_required
        fallback = _model_for(models, FALLBACK_ROUTE)
        assert fallback.calls == []
        accepted = characters.confirm_generation_fallback(source.job_id, request)
        done = _finished(registry, accepted.job_id)
        assert done.status == "SUCCEEDED"
        assert done.request_id == done.result.request.request_id == failed.request_id
        assert len({done.job_id, source.job_id, failed.request_id}) == 3
        assert fallback.calls == [
            "character_concept_selection",
            "character_planner_proposal",
            "character_draft_proposal_v1",
        ]
        assert service.failover_confirmation_store.get(failed.request_id) is None
        assert service.checkpoint_store.get(failed.request_id) is None
    finally:
        registry.shutdown()


def test_synchronous_generation_returns_generated_request_id():
    service, models, _ = _build_live_application()
    result = characters.generate(_payload(), _request(service))
    assert result.request.request_id
    assert len(_model_for(models, PRIMARY_ROUTE).calls) == 4


def test_synchronous_confirmation_keeps_generated_request_id():
    service, models, _ = _build_live_application(
        primary_failures={"character_concept_selection": "reasoning"},
        mode="confirm",
    )
    with pytest.raises(WebApplicationError) as caught:
        characters.generate(_payload(), _request(service))
    assert caught.value.code == "FALLBACK_CONFIRMATION_REQUIRED"
    request_id = caught.value.details["pending_failover_request_id"]
    assert request_id
    pending = service.failover_confirmation_store.get(request_id)
    checkpoint = service.checkpoint_store.get(request_id)
    assert pending.request_metadata["request_id"] == checkpoint.request_id == request_id
    assert checkpoint.request_metadata["request_id"] == request_id
    assert _model_for(models, FALLBACK_ROUTE).calls == []


def test_late_synchronous_failure_cannot_replace_newer_async_confirmation():
    entered = Event()
    release = Event()

    def delay_first_failure():
        if not entered.is_set():
            entered.set()
            assert release.wait(timeout=60)

    service, models, _ = _build_live_application(
        primary_failures={"character_concept_selection": "reasoning"},
        mode="confirm",
        on_primary_failure=delay_first_failure,
    )
    registry = LiveJobRegistry(max_workers=1)
    request = _request(service, registry)
    payload = _payload("shared_request")
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            older = pool.submit(characters.generate, payload, request)
            try:
                assert entered.wait(timeout=30)
                source = characters.submit_generation_job(payload, request)
                failed = _finished(registry, source.job_id)
                assert failed.error.code == "FALLBACK_CONFIRMATION_REQUIRED"
                pending = service.failover_confirmation_store.get(failed.request_id)
                checkpoint = service.checkpoint_store.get(failed.request_id)
                assert pending is not None and checkpoint is not None
            finally:
                release.set()
            with pytest.raises(WebApplicationError) as late:
                older.result(timeout=30)
            assert late.value.code == "FALLBACK_CONFIRMATION_REQUIRED"
        assert service.failover_confirmation_store.get(failed.request_id) is pending
        assert service.checkpoint_store.get(failed.request_id) is checkpoint
        assert characters.get_generation_job(source.job_id, request).fallback_confirmation_required
        accepted = characters.confirm_generation_fallback(source.job_id, request)
        done = _finished(registry, accepted.job_id)
        assert done.status == "SUCCEEDED" and done.request_id == failed.request_id
        assert _model_for(models, FALLBACK_ROUTE).calls == [
            "character_concept_selection",
            "character_planner_proposal",
            "character_draft_proposal_v1",
        ]
    finally:
        release.set()
        registry.shutdown()


def test_confirm_after_resume_during_cooldown_reuses_selector_checkpoint():
    service, models, _ = _build_live_application(
        primary_failures={"character_concept_selection": "full_timeout"}, mode="confirm",
    )
    registry = LiveJobRegistry(max_workers=1)
    request = _request(service, registry)
    try:
        first = characters.submit_generation_job(_payload(), request)
        failed = _finished(registry, first.job_id)
        assert failed.error.code == "FALLBACK_CONFIRMATION_REQUIRED"
        primary = _model_for(models, PRIMARY_ROUTE)
        previous_calls = list(primary.calls)
        retry = characters.resume_generation_job(first.job_id, request)
        cooldown = _finished(registry, retry.job_id)
        assert cooldown.error.code == "FALLBACK_CONFIRMATION_REQUIRED"
        assert primary.calls == previous_calls
        assert service.checkpoint_store.get(failed.request_id).next_stage == "selector"
        accepted = characters.confirm_generation_fallback(retry.job_id, request)
        completed = _finished(registry, accepted.job_id)
        assert completed.status == "SUCCEEDED"
        assert _model_for(models, FALLBACK_ROUTE).calls == [
            "character_concept_selection", "character_planner_proposal", "character_draft_proposal_v1",
        ]
        assert completed.result.audit["resumed_from_stage"] == "selector"
    finally:
        registry.shutdown()


def test_failed_confirmed_selector_resumes_on_its_authorized_route(monkeypatch):
    service, models, _ = _build_live_application(
        primary_failures={"character_concept_selection": "reasoning"},
        fallback_failures={"character_concept_selection": "rate_limit"},
        mode="confirm",
    )
    clock = _VirtualClock()
    monkeypatch.setattr(service.cooldown_registry, "_clock", clock)
    registry = LiveJobRegistry(max_workers=1)
    request = _request(service, registry)
    try:
        first = characters.submit_generation_job(_payload(), request)
        failed = _finished(registry, first.job_id)
        confirmed = characters.confirm_generation_fallback(first.job_id, request)
        child = _finished(registry, confirmed.job_id)
        assert child.error.code == "PROVIDER_FAILOVER_FAILED"
        primary = _model_for(models, PRIMARY_ROUTE)
        fallback = _model_for(models, FALLBACK_ROUTE)
        previous_calls = list(primary.calls)
        primary.failures.clear()
        fallback.failures.clear()
        clock.advance(120)
        resumed = characters.resume_generation_job(child.job_id, request)
        completed = _finished(registry, resumed.job_id)
        assert completed.status == "SUCCEEDED" and completed.request_id == failed.request_id
        assert primary.calls == previous_calls
        assert fallback.calls == [
            "character_concept_selection", "character_concept_selection",
            "character_planner_proposal", "character_draft_proposal_v1",
        ]
        assert completed.model == confirmed.model and resumed.model == confirmed.model
        assert completed.result.audit["resumed_from_stage"] == "selector"
    finally:
        registry.shutdown()


def test_timeout_winning_publication_cannot_authorize_late_confirmation(monkeypatch):
    service, models, _ = _build_live_application(
        primary_failures={"character_concept_selection": "reasoning"}, mode="confirm",
    )
    registry = LiveJobRegistry(max_workers=1)
    request = _request(service, registry)
    finish = registry._finish

    def timeout_before_publication(job_id, **kwargs):
        # The workflow has stored a pending confirmation but the registry timeout wins.
        registry._mark_timeout(job_id)
        finish(job_id, **kwargs)

    monkeypatch.setattr(registry, "_finish", timeout_before_publication)
    try:
        source = characters.submit_generation_job(_payload(), request)
        failed = _finished(registry, source.job_id)
        assert failed.error.code == "BACKEND_REQUEST_TIMEOUT"
        assert service.failover_confirmation_store.get(failed.request_id) is not None
        assert not characters.get_generation_job(source.job_id, request).fallback_confirmation_required
        with pytest.raises(WebApplicationError) as rejected:
            characters.confirm_generation_fallback(source.job_id, request)
        assert rejected.value.code == "FALLBACK_CONFIRMATION_NOT_AVAILABLE"
        assert set(registry._jobs) == {source.job_id}
        assert _model_for(models, FALLBACK_ROUTE).calls == []
    finally:
        registry.shutdown()


def test_checkpoint_expiry_does_not_restart_model(tmp_path, monkeypatch):
    model = _FailOnceModel("character_planner_proposal")
    service, app, registry = _live_api_application(tmp_path, model)
    request = Request({"type": "http", "app": app})
    clock = _VirtualClock()
    monkeypatch.setattr(service.checkpoint_store, "_clock", clock)
    try:
        source = characters.submit_generation_job(_payload(), request)
        failed = _finished(registry, source.job_id)
        assert failed.status == "FAILED" and model.failed
        assert characters.get_generation_job(source.job_id, request).resume_available
        before = list(model.formats)
        clock.advance(service.checkpoint_store.ttl_seconds)
        assert not characters.get_generation_job(source.job_id, request).resume_available
        with pytest.raises(WebApplicationError) as expired:
            characters.resume_generation_job(source.job_id, request)
        assert expired.value.code == "CHECKPOINT_NOT_AVAILABLE"
        assert model.formats == before
        assert set(registry._jobs) == {source.job_id}
        assert service.checkpoint_store.get(failed.request_id) is None
    finally:
        registry.shutdown()


def test_repeated_failure_can_only_resume_from_latest_attempt(tmp_path, monkeypatch):
    model = _FailOnceModel("character_draft_proposal_v1")
    service, app, registry = _live_api_application(tmp_path, model)
    request = Request({"type": "http", "app": app})
    clock = _VirtualClock()
    monkeypatch.setattr(service.cooldown_registry, "_clock", clock)
    try:
        source = characters.submit_generation_job(_payload(), request)
        failed = _finished(registry, source.job_id)
        assert failed.status == "FAILED" and model.failed
        before = len(model.formats)
        # Fail the resumed generator before it can save another stage checkpoint.
        model.failed = False
        child = characters.resume_generation_job(source.job_id, request)
        again = _finished(registry, child.job_id)
        assert again.status == "FAILED" and model.failed
        assert again.request_id == failed.request_id
        assert not characters.get_generation_job(source.job_id, request).resume_available
        assert characters.get_generation_job(child.job_id, request).resume_available
        with pytest.raises(WebApplicationError) as stale:
            characters.resume_generation_job(source.job_id, request)
        assert stale.value.code == "CHECKPOINT_NOT_AVAILABLE"
        assert model.formats[before:] == ["character_draft_proposal_v1"]
        # Two consecutive provider failures put the fake primary into cooldown.
        clock.advance(120)
        retry = characters.resume_generation_job(child.job_id, request)
        done = _finished(registry, retry.job_id)
        assert done.status == "SUCCEEDED", done.error.code if done.error is not None else None
        assert done.request_id == done.result.request.request_id == failed.request_id
        assert model.formats[before:] == ["character_draft_proposal_v1"] * 2
        assert service.checkpoint_store.get(failed.request_id) is None
    finally:
        registry.shutdown()


def test_replaying_resume_returns_the_running_child(tmp_path, monkeypatch):
    model = _FailOnceModel("character_draft_proposal_v1")
    service, app, registry = _live_api_application(tmp_path, model)
    request = Request({"type": "http", "app": app})
    entered = Event()
    release = Event()
    generate = model.generate

    def pause_generator(prompt):
        assert prompt.response_format == "character_draft_proposal_v1"
        entered.set()
        assert release.wait(timeout=60)
        return generate(prompt)

    try:
        source = characters.submit_generation_job(_payload(), request)
        failed = _finished(registry, source.job_id)
        assert failed.status == "FAILED" and model.failed
        before = len(model.formats)
        monkeypatch.setattr(model, "generate", pause_generator)
        child = characters.resume_generation_job(source.job_id, request)
        assert entered.wait(timeout=30)
        replay = characters.resume_generation_job(source.job_id, request)
        assert replay.status == "RUNNING" and replay.job_id == child.job_id
        assert set(registry._jobs) == {source.job_id, child.job_id}
        release.set()
        done = _finished(registry, child.job_id)
        assert done.status == "SUCCEEDED" and done.request_id == failed.request_id
        assert model.formats[before:] == ["character_draft_proposal_v1"]
        assert service.checkpoint_store.get(failed.request_id) is None
    finally:
        release.set()
        registry.shutdown()


def test_resume_after_queue_full_and_queued_cancellation(tmp_path):
    model = _FailOnceModel("character_draft_proposal_v1")
    service, app, registry = _live_api_application(tmp_path, model)
    request = Request({"type": "http", "app": app})
    entered = Event()
    release = Event()

    def block_worker():
        entered.set()
        assert release.wait(timeout=60)

    try:
        payload = _payload("retry_original")
        source = characters.submit_generation_job(payload, request)
        failed = _finished(registry, source.job_id)
        assert failed.status == "FAILED" and model.failed
        before = list(model.formats)
        replay = characters.submit_generation_job(payload, request)
        assert replay.job_id == source.job_id == failed.request_id
        assert set(registry._jobs) == {source.job_id}
        blocker = registry.submit(
            kind="character_generation",
            provider="offline",
            model="blocker",
            work=block_worker,
            timeout_seconds=60,
        )
        assert entered.wait(timeout=30)
        filler = registry.submit(
            kind="character_generation",
            provider="offline",
            model="queued",
            work=lambda: None,
            timeout_seconds=60,
        )
        with pytest.raises(WebApplicationError) as busy:
            characters.resume_generation_job(source.job_id, request)
        assert busy.value.status_code == 429 and busy.value.code == "LIVE_EXECUTION_BUSY"
        assert model.formats == before
        assert service.checkpoint_store.get(failed.request_id) is not None
        assert registry.cancel(filler.job_id).status == "CANCELLED"
        queued = characters.resume_generation_job(source.job_id, request)
        assert registry.get(queued.job_id).status == "PENDING"
        cancelled = characters.cancel_generation_job(queued.job_id, request)
        assert cancelled.status == "CANCELLED" and not cancelled.resume_available
        with pytest.raises(WebApplicationError) as invalid:
            characters.resume_generation_job(queued.job_id, request)
        assert invalid.value.code == "LIVE_JOB_NOT_RESUMABLE"
        assert model.formats == before
        assert characters.get_generation_job(source.job_id, request).resume_available
        release.set()
        assert _finished(registry, blocker.job_id).status == "SUCCEEDED"
        retry = characters.resume_generation_job(source.job_id, request)
        done = _finished(registry, retry.job_id)
        assert done.status == "SUCCEEDED" and done.request_id == failed.request_id
        assert model.formats[len(before):] == ["character_draft_proposal_v1"]
        assert service.checkpoint_store.get(failed.request_id) is None
    finally:
        release.set()
        registry.shutdown()


@pytest.mark.parametrize("confirm_first", [True, False])
def test_confirmation_and_resume_share_checkpoint_claim(monkeypatch, confirm_first):
    service, models, _ = _build_live_application(
        primary_failures={"character_concept_selection": "reasoning"},
        mode="confirm",
    )
    registry = LiveJobRegistry(max_workers=1)
    request = _request(service, registry)
    entered = Event()
    release = Event()
    submit = registry.submit

    def hold_first_submit(**options):
        if not entered.is_set():
            entered.set()
            assert release.wait(timeout=30)
        return submit(**options)

    try:
        source = characters.submit_generation_job(_payload(), request)
        failed = _finished(registry, source.job_id)
        assert failed.error.code == "FALLBACK_CONFIRMATION_REQUIRED"
        primary = _model_for(models, PRIMARY_ROUTE)
        fallback = _model_for(models, FALLBACK_ROUTE)
        # Simulate a recovered primary outside its cooldown. Both paths are viable.
        primary.failures.clear()
        service.cooldown_registry.clear()
        before = len(primary.calls)
        first, second = characters.confirm_generation_fallback, characters.resume_generation_job
        if not confirm_first:
            first, second = second, first
        monkeypatch.setattr(registry, "submit", hold_first_submit)
        with ThreadPoolExecutor(max_workers=1) as pool:
            winner = pool.submit(first, source.job_id, request)
            try:
                assert entered.wait(timeout=30)
                with pytest.raises(WebApplicationError) as conflict:
                    second(source.job_id, request)
                assert conflict.value.code == "CHECKPOINT_RECOVERY_IN_PROGRESS"
                assert conflict.value.status_code == 409 and conflict.value.retryable
            finally:
                release.set()
            accepted = winner.result(timeout=30)
        done = _finished(registry, accepted.job_id)
        assert done.status == "SUCCEEDED", done.error.code if done.error is not None else None
        assert done.request_id == failed.request_id
        assert set(registry._jobs) == {source.job_id, accepted.job_id}
        stages = [
            "character_concept_selection",
            "character_planner_proposal",
            "character_draft_proposal_v1",
        ]
        assert primary.calls[before:] == ([] if confirm_first else stages)
        assert fallback.calls == (stages if confirm_first else [])
        assert service.checkpoint_store.get(failed.request_id) is None
        assert service.failover_confirmation_store.get(failed.request_id) is None
    finally:
        release.set()
        registry.shutdown()


def test_concurrent_resume_executes_generator_once(tmp_path, monkeypatch):
    model = _FailOnceModel("character_draft_proposal_v1")
    service, app, registry = _live_api_application(tmp_path, model)
    request = Request({"type": "http", "app": app})
    try:
        source = characters.submit_generation_job(_payload("resume_race"), request)
        failed = _finished(registry, source.job_id)
        assert failed.status == "FAILED" and model.failed
        before = len(model.formats)
        start = Barrier(2, timeout=30)
        decided = Barrier(2, timeout=30)
        submit = registry.submit
        state = local()

        def submit_together(**options):
            state.submitting = True
            decided.wait()
            return submit(**options)

        def resume():
            start.wait()
            try:
                return characters.resume_generation_job(source.job_id, request)
            except WebApplicationError as error:
                return error
            finally:
                # Both requests must have decided before a fast model can finish.
                if not getattr(state, "submitting", False):
                    decided.wait()

        monkeypatch.setattr(registry, "submit", submit_together)
        with ThreadPoolExecutor(max_workers=2) as pool:
            replies = list(pool.map(lambda _: resume(), range(2)))
        submitted = set(registry._jobs) - {source.job_id}
        completed = [_finished(registry, job_id) for job_id in submitted]
        assert model.formats[before:] == ["character_draft_proposal_v1"], len(submitted)
        assert len(submitted) == 1 and completed[0].status == "SUCCEEDED"
        assert completed[0].result.request.request_id == failed.request_id
        assert service.checkpoint_store.get(failed.request_id) is None
        assert {r.job_id for r in replies if not isinstance(r, WebApplicationError)} == submitted
        for reply in replies:
            if isinstance(reply, WebApplicationError):
                assert reply.code == "CHECKPOINT_RECOVERY_IN_PROGRESS"
                assert reply.status_code == 409 and reply.retryable
    finally:
        registry.shutdown()
