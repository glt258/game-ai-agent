from __future__ import annotations

import threading
from dataclasses import replace

import pytest

from agents import (
    CancellationToken,
    InvocationPolicy,
    LiveExecutionProgress,
    LiveLLMAdapter,
    ModelAuthenticationError,
    ModelCancelledError,
    ModelDeadlineExceededError,
    ModelRateLimitError,
    ModelUnavailableError,
    OperationDeadline,
    ProviderClientError,
    ProviderCompletion,
    current_invocation_context,
    default_invocation_context,
    invocation_context,
)
from agents.reliability import generation_phase
from web.errors import WebApplicationError
from web.services.live_jobs import LiveJobRegistry


class _Client:
    def __init__(self, outcomes: list[object]) -> None:
        self.outcomes = list(outcomes)
        self.calls: list[dict[str, object]] = []

    def complete(self, **request: object) -> ProviderCompletion:
        self.calls.append(request)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome  # type: ignore[return-value]


def _adapter(client: _Client, **kwargs: object) -> LiveLLMAdapter:
    return LiveLLMAdapter(
        client,
        provider="openai",
        model="test-model",
        sleep=lambda _seconds: None,
        **kwargs,
    )


def test_operation_deadline_uses_monotonic_remaining_budget() -> None:
    now = [10.0]
    deadline = OperationDeadline(2.0, monotonic=lambda: now[0])
    now[0] = 11.25
    assert deadline.remaining_seconds() == pytest.approx(0.75)
    assert not deadline.expired()
    now[0] = 12.0
    assert deadline.expired()


def test_character_v2_stage_timeline_fits_600_seconds_but_not_240() -> None:
    stage_durations = (
        ("search_and_selector", 122.0),
        ("planner", 122.171),
        ("generator", 30.0),
    )

    def elapsed_stages(budget: float) -> tuple[str, ...]:
        now = [0.0]
        deadline = OperationDeadline(budget, monotonic=lambda: now[0])
        completed = []
        for stage, duration in stage_durations:
            now[0] += duration
            if deadline.expired():
                break
            completed.append(stage)
        return tuple(completed)

    assert elapsed_stages(240.0) == ("search_and_selector",)
    assert elapsed_stages(600.0) == (
        "search_and_selector",
        "planner",
        "generator",
    )


def test_parent_invocation_context_owns_one_session_affinity_id():
    with default_invocation_context(budget_seconds=2.0):
        first = current_invocation_context().provider_session_id
        with default_invocation_context(budget_seconds=2.0):
            assert current_invocation_context().provider_session_id == first
    with default_invocation_context(budget_seconds=2.0):
        second = current_invocation_context().provider_session_id
    assert first != second


def test_adapter_retries_transient_failure_with_bounded_attempts() -> None:
    client = _Client(
        [
            ProviderClientError("rate_limit", retryable=True, status_code=429),
            ProviderCompletion(text='{"segments":[{"segment_id":"1","kind":"non_factual","text":"这件事值得继续核实。","evidence_ids":[]}]}'),
        ]
    )
    _adapter(client, max_retries=1).generate(_prompt())
    assert len(client.calls) == 2
    assert client.calls[0]["timeout_seconds"] == 30.0


@pytest.mark.parametrize(
    ("attempt_timeout_cap", "deadline_seconds", "expected_timeout_seconds"),
    (
        (120.0, 240.0, 120.0),
        (90.0, 240.0, 90.0),
        (120.0, 60.0, 60.0),
        (600.0, 600.0, 180.0),
        (600.0, 50.0, 50.0),
    ),
)
def test_prompt_timeout_is_not_truncated_to_legacy_30_seconds_and_respects_limits(
    attempt_timeout_cap: float,
    deadline_seconds: float,
    expected_timeout_seconds: float,
) -> None:
    response = ProviderCompletion(
        text=(
            '{"segments":[{"segment_id":"1","kind":"non_factual",'
            '"text":"这件事值得继续核实。","evidence_ids":[]}]}'
        )
    )
    client = _Client([response])
    deadline = OperationDeadline(deadline_seconds, monotonic=lambda: 0.0)
    policy = InvocationPolicy(
        max_attempts=1,
        attempt_timeout_cap=attempt_timeout_cap,
        operation_deadline_seconds=deadline_seconds,
    )
    prompt = replace(_prompt(), request_timeout_seconds=180.0)

    with invocation_context(
        deadline=deadline,
        cancellation=CancellationToken(),
        policy=policy,
    ):
        turn = _adapter(
            client,
            timeout_seconds=180.0,
            max_retries=0,
        ).generate(prompt)

    assert client.calls[0]["timeout_seconds"] == expected_timeout_seconds
    assert turn.invocation.attempts[0].effective_attempt_timeout_ms == pytest.approx(
        expected_timeout_seconds * 1000.0
    )


def test_adapter_maps_non_retryable_provider_categories() -> None:
    for kind, expected in (
        ("authentication", ModelAuthenticationError),
        ("rate_limit", ModelRateLimitError),
        ("unavailable", ModelUnavailableError),
    ):
        client = _Client([ProviderClientError(kind, retryable=False)])
        with pytest.raises(expected):
            _adapter(client, max_retries=3).generate(_prompt())
        assert len(client.calls) == 1


def test_adapter_does_not_call_provider_after_cancellation() -> None:
    token = CancellationToken()
    token.cancel()
    client = _Client([ProviderCompletion(text="unused")])
    with pytest.raises(ModelCancelledError):
        _adapter(client, cancellation=token).generate(_prompt())
    assert client.calls == []


def test_adapter_does_not_retry_after_expired_deadline() -> None:
    client = _Client([ProviderCompletion(text="unused")])
    now = [10.0]
    deadline = OperationDeadline(1, monotonic=lambda: now[0])
    now[0] += 1
    with pytest.raises(ModelDeadlineExceededError):
        with invocation_context(
            deadline=deadline,
            cancellation=CancellationToken(),
            policy=InvocationPolicy(max_attempts=3, attempt_timeout_cap=1),
        ):
            _adapter(client).generate(_prompt())
    assert client.calls == []


def test_invalid_live_job_timeout_is_rejected_before_work() -> None:
    registry = LiveJobRegistry(max_workers=1, max_in_flight=1)
    started = threading.Event()
    try:
        with pytest.raises(WebApplicationError) as invalid:
            registry.submit(
                kind="skill_playground", provider="openai", model="m",
                work=started.set, timeout_seconds=0.02,
            )
        assert invalid.value.code == "LIVE_JOB_TIMEOUT_INVALID"
        assert invalid.value.status_code == 400
        assert not started.is_set()
    finally:
        registry.shutdown()


def _exercise_running_timeout(registry: LiveJobRegistry, *, late_error: bool) -> None:
    """Keep the worker inside work() until the timeout and 429 have been observed."""
    started = threading.Event()
    release = threading.Event()
    resumed = threading.Event()

    def work() -> str:
        started.set()
        assert release.wait(10)
        resumed.set()
        if late_error:
            raise RuntimeError("late provider detail")
        return "late-success"

    first = registry.submit(kind="skill_playground", provider="openai", model="m", work=work)
    try:
        assert started.wait(5)
        assert registry.get(first.job_id).status == "RUNNING"
        registry._mark_timeout(first.job_id)
        timed_out = registry.get(first.job_id)
        assert timed_out.status == "FAILED"
        assert timed_out.error is not None and timed_out.error.code == "BACKEND_REQUEST_TIMEOUT"
        with pytest.raises(WebApplicationError) as busy:
            registry.submit(kind="skill_playground", provider="openai", model="m", work=lambda: None)
        assert busy.value.code == "LIVE_EXECUTION_BUSY"
        assert busy.value.status_code == 429
    finally:
        release.set()
    # A single-worker fence waits for the previous Future's callbacks as well as work().
    registry._executor.submit(lambda: None).result(timeout=5)
    assert resumed.is_set()
    final = registry.get(first.job_id)
    assert final.status == "FAILED" and final.result is None
    assert final.error is not None and final.error.code == "BACKEND_REQUEST_TIMEOUT"
    second = registry.submit(kind="skill_playground", provider="openai", model="m", work=lambda: "second")
    registry._executor.submit(lambda: None).result(timeout=5)
    assert registry.get(second.job_id).result == "second"


def test_job_timeout_keeps_physical_capacity_until_worker_settles() -> None:
    registry = LiveJobRegistry(max_workers=1, max_in_flight=1, timeout_seconds=1)
    try:
        _exercise_running_timeout(registry, late_error=False)
    finally:
        registry.shutdown()


def test_late_failure_cannot_replace_timeout_and_shutdown_rejects_new_work() -> None:
    registry = LiveJobRegistry(max_workers=1, max_in_flight=1, timeout_seconds=1)
    try:
        _exercise_running_timeout(registry, late_error=True)
    finally:
        registry.shutdown()
    with pytest.raises(WebApplicationError) as closed:
        registry.submit(kind="skill_playground", provider="openai", model="m", work=lambda: None)
    assert closed.value.code == "LIVE_EXECUTION_SHUTDOWN"


def test_timeout_progress_snapshot_freezes_and_suppresses_late_updates() -> None:
    deadline = OperationDeadline(10.0, monotonic=lambda: 1.0)
    progress = LiveExecutionProgress(deadline=deadline)
    progress.mark_action_round(round_index=6, tool_invocation="optional", tool_count=9)
    progress.provider_call_started()

    frozen = progress.freeze(timeout_source="LIVE_EXECUTION_BUDGET")
    progress.provider_attempt_completed()
    progress.logical_invocation_completed()

    assert frozen.to_dict() == {
        "timeout_source": "LIVE_EXECUTION_BUDGET",
        "execution_phase": "ACTION_LOOP",
        "action_phase": "LATER_ACTION",
        "action_round_index": 6,
        "semantic_tool_choice": "OPTIONAL",
        "wire_tool_choice": None,
        "logical_invocations_completed": 0,
        "provider_attempts_completed": 0,
        "provider_call_in_flight": True,
        "last_completed_stage": "ACTION_RECEIVED",
        "queue_wait_ms": 0.0,
        "action_loop_ms": 0.0,
        "finalization_context_ms": 0.0,
        "final_provider_ms": 0.0,
        "final_provider_start_offset_ms": None,
        "final_provider_remaining_budget_ms": None,
        "logical_invocation_index": None,
        "logical_invocation_started_offset_ms": None,
        "logical_invocation_remaining_budget_ms": None,
        "current_provider_attempt_index": 1,
        "provider_attempts_started": 1,
        "logical_invocations_started": 0,
        "current_generation_phase": None,
    }
    assert progress.snapshot() == frozen


def test_generation_phase_is_visible_and_restored_in_live_progress() -> None:
    deadline = OperationDeadline(5.0)
    progress = LiveExecutionProgress(deadline=deadline)
    policy = InvocationPolicy(max_attempts=1, attempt_timeout_cap=5.0)

    with invocation_context(
        deadline=deadline,
        cancellation=CancellationToken(),
        policy=policy,
        progress=progress,
    ):
        with generation_phase("v2_generation"):
            assert progress.snapshot().current_generation_phase == "v2_generation"
            with generation_phase("planner"):
                assert progress.snapshot().current_generation_phase == "planner"
            assert progress.snapshot().current_generation_phase == "v2_generation"
        assert progress.snapshot().current_generation_phase is None


def test_registry_timeout_exposes_safe_progress_and_keeps_terminal_state() -> None:
    registry = LiveJobRegistry(max_workers=1, max_in_flight=1, timeout_seconds=10, ttl_seconds=1)
    started = threading.Event()
    release = threading.Event()
    settled = threading.Event()

    def work() -> str:
        progress = current_invocation_context().progress
        progress.mark_action_round(round_index=1, tool_invocation="required", tool_count=9)
        progress.provider_call_started()
        started.set()
        release.wait(1)
        progress.provider_attempt_completed()
        settled.set()
        return "late-success"

    first = registry.submit(kind="character_generation", provider="openai", model="m", work=work)
    assert started.wait(1)
    registry._mark_timeout(first.job_id)  # noqa: SLF001 - deterministic timer seam
    timed_out = registry.get(first.job_id)
    assert timed_out.error is not None
    assert timed_out.error.code == "BACKEND_REQUEST_TIMEOUT"
    assert timed_out.error.details["timeout_source"] == "LIVE_EXECUTION_BUDGET"
    assert timed_out.error.details["execution_phase"] == "ACTION_LOOP"
    assert timed_out.error.details["action_phase"] == "INITIAL_CANON_REQUIRED"
    assert timed_out.error.details["action_round_index"] == 1
    assert timed_out.error.details["provider_call_in_flight"] is True
    release.set()
    assert settled.wait(1)
    final = registry.get(first.job_id)
    assert final.error is not None and final.error.code == "BACKEND_REQUEST_TIMEOUT"
    assert final.error.details["provider_call_in_flight"] is True
    registry.shutdown()


def _prompt():
    from agents.models import AgentPrompt, NpcCharacterView, NpcRuntimeView

    return AgentPrompt(
        system_contract="test",
        character=NpcCharacterView(
            "c", "C", "", (), (), "", "", (), "", ""
        ),
        runtime=NpcRuntimeView("s", "", None, (), ()),
        messages=(),
        available_tools=(),
        session_id="test",
        turn_number=1,
    )
