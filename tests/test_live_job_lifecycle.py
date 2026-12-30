"""Exercise registry admission, timeout and reclamation with real worker threads."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator
from types import SimpleNamespace

import pytest

from web.errors import WebApplicationError
from web.services import live_jobs
from web.services.live_jobs import LiveJobRegistry, LiveJobSnapshot


class _Clock:
    now = 100.0

    def __call__(self) -> float:
        return self.now


class _ManualTimer(threading.Timer):
    def start(self) -> None:
        """The test delivers the registered callback at a controlled interleaving."""

    def fire(self) -> None:
        # A timer may already be dispatched when cancellation wins the registry lock.
        self.function(*self.args, **self.kwargs)


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> _Clock:
    # Keep real RLocks and executor threads, replacing only this module's timer.
    monkeypatch.setattr(
        live_jobs, "threading", SimpleNamespace(Timer=_ManualTimer, RLock=threading.RLock)
    )
    return _Clock()


@pytest.fixture
def registry(clock: _Clock) -> Iterator[LiveJobRegistry]:
    jobs = LiveJobRegistry(max_workers=1, max_in_flight=2, ttl_seconds=0.3, clock=clock)
    try:
        yield jobs
    finally:
        jobs.shutdown()


def _submit(
    registry: LiveJobRegistry,
    job_id: str,
    work: Callable[[], object],
    budget: float = 60,
) -> LiveJobSnapshot:
    return registry.submit(
        kind="skill_playground", provider="fake", model="offline", job_id=job_id,
        timeout_seconds=budget, work=work,
    )


def _block_worker(registry: LiveJobRegistry, job_id: str, release: threading.Event) -> None:
    entered = threading.Event()

    def work() -> str:
        entered.set()
        assert release.wait(10)
        return "finished"

    _submit(registry, job_id, work)
    assert entered.wait(5)
    assert registry.get(job_id).status == "RUNNING"


def _drain(registry: LiveJobRegistry) -> None:
    # Future.result() alone can return before its done callbacks finish. A one-worker
    # queue fence also waits for those callbacks without guessing a sleep interval.
    registry._executor.submit(lambda: None).result(timeout=5)


def _assert_busy(registry: LiveJobRegistry) -> None:
    with pytest.raises(WebApplicationError) as busy:
        _submit(registry, "overflow", lambda: None)
    assert busy.value.code == "LIVE_EXECUTION_BUSY" and busy.value.status_code == 429


def _assert_gone(registry: LiveJobRegistry, *job_ids: str) -> None:
    for job_id in job_ids:
        with pytest.raises(WebApplicationError) as missing:
            registry.get(job_id)
        assert missing.value.code == "LIVE_JOB_NOT_FOUND" and missing.value.status_code == 404


def test_queued_timeout_returns_all_slots_and_expires(registry, clock) -> None:
    release = threading.Event()
    body = threading.Event()
    try:
        _block_worker(registry, "first", release)
        assert _submit(registry, "second", body.set, budget=1).status == "PENDING"
        second = registry._jobs["second"]
        clock.now += 1
        second.timer.fire()
        timeout = registry.get("second")
        assert timeout.status == "FAILED" and timeout.error.code == "BACKEND_REQUEST_TIMEOUT"
        assert not body.is_set()
    finally:
        release.set()
    _drain(registry)
    assert registry.get("first").result == "finished"
    assert second.future.done() and not body.is_set()
    assert second.worker_settled
    clock.now += 0.31
    _assert_gone(registry, "first", "second")

    release.clear()
    try:
        _block_worker(registry, "third", release)
        assert _submit(registry, "fourth", lambda: 4).status == "PENDING"
        _assert_busy(registry)
    finally:
        release.set()
    _drain(registry)
    assert registry.get("fourth").result == 4


def test_queued_cancellation_is_immediate_but_running_cancel_waits_for_future(registry, clock):
    release = threading.Event()
    body = threading.Event()
    try:
        _block_worker(registry, "running", release)
        _submit(registry, "queued", body.set)
        assert registry.cancel("queued").status == "CANCELLED"
        assert registry._jobs["queued"].future.cancelled()
        _submit(registry, "replacement", lambda: 3)
        assert registry.cancel("running").status == "CANCELLED"
        clock.now += 0.31
        _assert_gone(registry, "queued")
        assert registry.get("running").status == "CANCELLED"
        _assert_busy(registry)
    finally:
        release.set()
    _drain(registry)
    assert not body.is_set()
    _assert_gone(registry, "running")
    assert registry.get("replacement").result == 3


@pytest.mark.parametrize("terminal", ["CANCELLED", "FAILED"])
def test_dequeued_pending_job_keeps_capacity_until_early_return(
    registry, clock, monkeypatch, terminal
):
    """Cover Future.cancel() losing to the executor before _execute takes the lock."""
    taken = threading.Event()
    release = threading.Event()
    body = threading.Event()
    execute = registry._execute

    def before_execute(job_id, work):
        taken.set()
        assert release.wait(10)
        execute(job_id, work)

    monkeypatch.setattr(registry, "_execute", before_execute)
    try:
        _submit(registry, "taken", body.set, budget=1)
        assert taken.wait(5)
        assert registry.get("taken").status == "PENDING"
        if terminal == "CANCELLED":
            registry.cancel("taken")
        else:
            clock.now += 1
            registry._jobs["taken"].timer.fire()
        clock.now += 0.31
        assert registry.get("taken").status == terminal
        assert registry._jobs["taken"].future.running()
        _submit(registry, "queued", lambda: 2)
        _assert_busy(registry)
    finally:
        release.set()
    _drain(registry)
    assert not body.is_set()
    _assert_gone(registry, "taken")
    assert registry.get("queued").result == 2


def test_success_published_before_future_exit_still_uses_a_slot(registry, clock, monkeypatch):
    """Hold the worker after publishing SUCCEEDED, before its Future completes."""
    published = threading.Event()
    release = threading.Event()
    execute = registry._execute

    def hold_after_execute(job_id, work):
        execute(job_id, work)
        published.set()
        assert release.wait(10)

    monkeypatch.setattr(registry, "_execute", hold_after_execute)
    try:
        _submit(registry, "published", lambda: 1)
        assert published.wait(5)
        clock.now += 0.31
        assert registry.get("published").result == 1
        _submit(registry, "queued", lambda: 2)
        _assert_busy(registry)
    finally:
        release.set()
    _drain(registry)
    _assert_gone(registry, "published")
    assert registry.get("queued").result == 2


def test_timeout_and_completion_publish_one_terminal_state(registry):
    barrier = threading.Barrier(2, timeout=5)
    states = []

    def work():
        barrier.wait()
        return "ok"

    job = registry.submit(
        kind="skill_playground", provider="fake", model="offline", work=work,
        on_state_change=lambda snapshot: states.append(snapshot.status),
    )
    barrier.wait()
    registry._jobs[job.job_id].timer.fire()
    _drain(registry)
    final = registry.get(job.job_id)
    assert states == ["PENDING", "RUNNING", final.status]
    if final.status == "SUCCEEDED":
        assert final.result == "ok" and final.error is None
    else:
        assert final.status == "FAILED" and final.error.code == "BACKEND_REQUEST_TIMEOUT"
        assert final.result is None


def test_delayed_timer_cannot_start_or_publish_work_after_deadline(registry, clock):
    release = threading.Event()
    started = threading.Event()
    body = threading.Event()

    def hold():
        started.set()
        assert release.wait(10)
        return "late"

    try:
        _submit(registry, "running", hold, budget=1)
        assert started.wait(5)
        _submit(registry, "queued", body.set, budget=1)
        clock.now += 1
    finally:
        release.set()
    _drain(registry)
    assert not body.is_set()
    for job_id in ("running", "queued"):
        snapshot = registry.get(job_id)
        assert snapshot.status == "FAILED" and snapshot.error.code == "BACKEND_REQUEST_TIMEOUT"
        assert snapshot.result is None


def test_old_timer_cannot_timeout_reused_job_id(registry, clock):
    _submit(registry, "reused", lambda: 1)
    _drain(registry)
    timer = registry._jobs["reused"].timer
    clock.now += 0.31
    _assert_gone(registry, "reused")
    release = threading.Event()
    try:
        _block_worker(registry, "reused", release)
        timer.fire()
        assert registry.get("reused").status == "RUNNING"
    finally:
        release.set()
    _drain(registry)
    assert registry.get("reused").result == "finished"


@pytest.mark.parametrize("failure", ["construct", "start"])
def test_timer_failure_cannot_run_unacknowledged_work(registry, clock, monkeypatch, failure):
    """An accepted Future must not start the body when timer setup fails under the lock."""
    body = threading.Event()

    def unavailable(*args, **kwargs):
        raise RuntimeError("simulated timer failure")

    with monkeypatch.context() as patch:
        if failure == "construct":
            patch.setattr(live_jobs.threading, "Timer", unavailable)
        else:
            patch.setattr(_ManualTimer, "start", unavailable)
        with pytest.raises(WebApplicationError) as failed:
            _submit(registry, "timer-failed", body.set)
    assert failed.value.status_code == 503
    assert failed.value.code == "LIVE_EXECUTION_SUBMIT_FAILED"
    _drain(registry)
    assert not body.is_set()
    assert registry.get("timer-failed").status == "FAILED"
    assert registry._jobs["timer-failed"].worker_settled
    clock.now += 0.31
    _assert_gone(registry, "timer-failed")
    _submit(registry, "retry-timer", lambda: "ok")
    _drain(registry)
    assert registry.get("retry-timer").result == "ok"


def test_unavailable_diagnostic_path_does_not_break_timeout_or_ttl(registry, clock, monkeypatch, caplog):
    from runtime_paths import RuntimePathError
    from web import app

    def unavailable():
        raise RuntimePathError("no application data directory")

    monkeypatch.setattr(app, "_diagnostic_log_path", unavailable)
    release = threading.Event()
    try:
        _block_worker(registry, "no-directory", release)
        clock.now += 60
        registry._jobs["no-directory"].timer.fire()
        assert registry.get("no-directory").error.code == "BACKEND_REQUEST_TIMEOUT"
        assert "web_diagnostic_persist_failed" in caplog.text
    finally:
        release.set()
    _drain(registry)
    clock.now += 0.31
    _assert_gone(registry, "no-directory")


def test_submit_failure_is_terminal_without_a_future(registry, clock, monkeypatch):
    def reject(*args):
        raise RuntimeError("executor closed")

    with monkeypatch.context() as patch:
        patch.setattr(registry._executor, "submit", reject)
        with pytest.raises(WebApplicationError) as rejected:
            _submit(registry, "rejected", lambda: None)
    assert rejected.value.code == "LIVE_EXECUTION_SUBMIT_FAILED"
    assert registry.get("rejected").status == "FAILED"
    assert registry._jobs["rejected"].future is None
    release = threading.Event()
    try:
        _block_worker(registry, "first", release)
        _submit(registry, "second", lambda: 2)
        _assert_busy(registry)
    finally:
        release.set()
    _drain(registry)
    clock.now += 0.31
    _assert_gone(registry, "rejected", "first", "second")


@pytest.mark.parametrize("before_registry_start", [False, True])
def test_shutdown_while_executor_has_taken_work(registry, clock, monkeypatch, before_registry_start):
    """Future.running() may already be true while the registry still says PENDING."""
    entered = threading.Event()
    release = threading.Event()
    body = threading.Event()
    queued_body = threading.Event()
    done = threading.Event()
    execute = registry._execute

    def hold():
        entered.set()
        assert release.wait(10)

    def before_execute(job_id, work):
        hold()
        execute(job_id, work)

    if before_registry_start:
        monkeypatch.setattr(registry, "_execute", before_execute)
    try:
        _submit(registry, "taken", body.set if before_registry_start else hold)
        assert entered.wait(5)
        taken = registry._jobs["taken"]
        assert taken.future.running()
        taken.future.add_done_callback(lambda _: done.set())
        _submit(registry, "queued", queued_body.set)
        registry.shutdown()
        registry.shutdown()
        for job_id in ("taken", "queued"):
            stopped = registry.get(job_id)
            assert stopped.status == "FAILED" and stopped.error.code == "LIVE_EXECUTION_CANCELLED"
        assert registry._jobs["queued"].future.cancelled()
        clock.now += 0.31
        _assert_gone(registry, "queued")
        assert registry.get("taken").status == "FAILED"
        with pytest.raises(WebApplicationError) as closed:
            _submit(registry, "extra", lambda: 0)
        assert closed.value.code == "LIVE_EXECUTION_SHUTDOWN"
    finally:
        release.set()
    assert done.wait(5)
    assert not body.is_set() and not queued_body.is_set()
    _assert_gone(registry, "taken")


def test_capacity_recovers_after_repeated_queued_and_running_timeouts(registry, clock):
    """Every round must admit exactly two jobs, including after the preceding timeout."""
    for _ in range(32):
        release = threading.Event()
        body = threading.Event()
        try:
            _block_worker(registry, "running", release)
            _submit(registry, "queued", body.set, budget=1)
            _assert_busy(registry)
            clock.now += 1
            registry._jobs["queued"].timer.fire()
            clock.now += 59
            registry._jobs["running"].timer.fire()
            clock.now += 0.31
            assert registry.get("running").status == "FAILED"
        finally:
            release.set()
        _drain(registry)
        assert not body.is_set()
        _assert_gone(registry, "running", "queued")
    release.clear()
    try:
        _block_worker(registry, "final-first", release)
        _submit(registry, "final-second", lambda: 2)
        _assert_busy(registry)
    finally:
        release.set()
    _drain(registry)
    assert registry.get("final-first").result == "finished"
    assert registry.get("final-second").result == 2
