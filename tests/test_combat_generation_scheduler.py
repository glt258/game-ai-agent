from __future__ import annotations

import threading
import time

from web.services.combat_generation_scheduler import CombatGenerationScheduler


def test_worker_capacity_is_released_after_completion_projection() -> None:
    scheduler = CombatGenerationScheduler(max_workers=1)
    worker_started = threading.Event()
    finish_worker = threading.Event()
    completion_projected = threading.Event()

    def worker(run_id, provider, *, start_stage):
        assert (run_id, provider, start_stage) == ("run-one", None, "compile")
        worker_started.set()
        assert finish_worker.wait(timeout=5)

    def completed(run_id, future):
        assert run_id == "run-one"
        assert future.exception() is None
        completion_projected.set()

    try:
        assert scheduler.try_reserve()
        future = scheduler.submit_reserved(
            "run-one",
            None,
            start_stage="compile",
            worker=worker,
            on_completed=completed,
        )
        assert worker_started.wait(timeout=2)
        assert not scheduler.try_reserve()

        finish_worker.set()
        future.result(timeout=5)
        assert completion_projected.wait(timeout=2)

        deadline = time.monotonic() + 2
        reserved = False
        while time.monotonic() < deadline:
            if scheduler.try_reserve():
                reserved = True
                break
            time.sleep(0.01)
        assert reserved
        scheduler.release_reservation()
    finally:
        finish_worker.set()
        scheduler.shutdown()
