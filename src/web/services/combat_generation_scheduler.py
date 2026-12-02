"""Bounded background scheduling for Combat generation runs.

The application owns Run state transitions and worker failure persistence. This
module owns only the executor capacity lease and the exactly-once release that
surrounds worker submission and completion.
"""

from __future__ import annotations

from concurrent.futures import Executor, Future, ThreadPoolExecutor
from threading import BoundedSemaphore
from typing import Any, Callable

ACTIVE_GENERATION_WORKERS = 2


class CombatGenerationScheduler:
    """Reserve bounded worker capacity and release it after every terminal path."""

    def __init__(self, *, max_workers: int = ACTIVE_GENERATION_WORKERS) -> None:
        if max_workers < 1:
            raise ValueError("max_workers must be positive")
        self._capacity = BoundedSemaphore(max_workers)
        self._executor: Executor = ThreadPoolExecutor(
            max_workers=max_workers,
            thread_name_prefix="combat-skillkit-generation",
        )

    def shutdown(self) -> None:
        """Stop accepting work while preserving the status of in-flight Runs."""

        self._executor.shutdown(wait=False, cancel_futures=False)

    def try_reserve(self) -> bool:
        """Claim one worker slot before the caller persists a queued Run."""

        return self._capacity.acquire(blocking=False)

    def release_reservation(self) -> None:
        """Release a slot when Run creation fails before worker submission."""

        self._capacity.release()

    def submit_reserved(
        self,
        run_id: str,
        provider: Any,
        *,
        start_stage: str,
        worker: Callable[..., None],
        on_completed: Callable[[str, Future[None]], None],
    ) -> Future[None]:
        """Submit already-reserved work and release its lease on every outcome.

        The caller keeps ownership of a reservation when submission itself
        raises, so it can roll back the associated Run transition. Once a
        Future exists, its completion callback owns release even if the
        application's terminal-status persistence callback raises.
        """

        future = self._executor.submit(
            worker,
            run_id,
            provider,
            start_stage=start_stage,
        )

        def finish(completed: Future[None]) -> None:
            try:
                on_completed(run_id, completed)
            finally:
                self.release_reservation()

        future.add_done_callback(finish)
        return future
