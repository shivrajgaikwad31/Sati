"""Execution and Concurrency Controller.

Runs the jobs the Master Agent hands it, with a concurrency cap, an optional
limit on total model calls per run, bounded exponential backoff for retries,
and per-agent timing. It never decides *what* runs: the orchestrator does.
"""

from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable

DEFAULT_BACKOFF_BASE = 0.5
DEFAULT_BACKOFF_CAP = 8.0


class ExecutionController:
    def __init__(
        self,
        max_concurrency: int,
        *,
        max_model_calls: int | None = None,
        backoff_base: float = DEFAULT_BACKOFF_BASE,
        backoff_cap: float = DEFAULT_BACKOFF_CAP,
        sleep: Callable[[float], None] = time.sleep,
    ):
        if max_concurrency < 1:
            raise ValueError("max_concurrency must be at least 1")
        if max_model_calls is not None and max_model_calls < 1:
            raise ValueError("max_model_calls must be positive")
        self.max_concurrency = max_concurrency
        self.max_model_calls = max_model_calls
        self._backoff_base = backoff_base
        self._backoff_cap = backoff_cap
        self._sleep = sleep
        self._lock = threading.Lock()
        self._running = 0
        self.calls_made = 0
        self.peak_concurrency = 0

    @property
    def calls_remaining(self) -> int | None:
        if self.max_model_calls is None:
            return None
        return max(0, self.max_model_calls - self.calls_made)

    def backoff(self, failed_attempts: int) -> float:
        """Sleep before a retry: base * 2^(n-1), capped. Returns the delay used."""
        delay = min(self._backoff_cap, self._backoff_base * 2 ** max(0, failed_attempts - 1))
        if delay > 0:
            self._sleep(delay)
        return delay

    def run(self, jobs: dict[str, Callable[[], object]]) -> dict[str, tuple[object, float]]:
        """Run jobs in parallel. Returns {id: (result or exception, seconds)}."""
        if not jobs:
            return {}
        remaining = self.calls_remaining
        if remaining is not None and len(jobs) > remaining:
            raise RuntimeError("model call limit would be exceeded; caller must check first")
        with self._lock:
            self.calls_made += len(jobs)
        workers = min(self.max_concurrency, len(jobs))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {job_id: pool.submit(self._timed, job) for job_id, job in jobs.items()}
            return {job_id: future.result() for job_id, future in futures.items()}

    def _timed(self, job: Callable[[], object]) -> tuple[object, float]:
        with self._lock:
            self._running += 1
            self.peak_concurrency = max(self.peak_concurrency, self._running)
        start = time.perf_counter()
        try:
            outcome: object = job()
        except Exception as exc:  # returned to the orchestrator, which marks FAILED
            outcome = exc
        finally:
            with self._lock:
                self._running -= 1
        return outcome, time.perf_counter() - start
