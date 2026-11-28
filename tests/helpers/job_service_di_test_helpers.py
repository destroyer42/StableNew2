"""Centralized DI test helpers for JobService, Runner, and History.

PR-0114C-Ty: This module provides helper functions for constructing
JobService and other components with stubbed runner and history
dependencies for tests. AppController has its own builder,
``tests.helpers.app_controller_factory.make_test_app_controller``.

Usage:
    from tests.helpers.job_service_di_test_helpers import (
        make_stubbed_job_service,
        stub_runner_factory,
    )

    # Create a stubbed JobService directly
    job_service = make_stubbed_job_service()

These helpers ensure tests don't spawn real worker threads or attempt
to execute SD/WebUI pipelines.
"""

from __future__ import annotations

from collections.abc import Callable

from src.controller.job_history_service import NullHistoryService
from src.controller.job_service import JobService
from src.queue.job_queue import JobQueue
from src.queue.stub_runner import StubRunner


def stub_runner_factory(
    job_queue: JobQueue,
    run_callable: Callable | None = None,
) -> StubRunner:
    """Factory that creates StubRunner instead of SingleNodeJobRunner.

    Use this factory when constructing JobService in tests that should not
    execute real pipelines.

    Args:
        job_queue: The job queue to manage.
        run_callable: Optional callable for job execution (ignored by StubRunner).

    Returns:
        A StubRunner instance that does not execute real jobs.
    """
    return StubRunner(
        job_queue=job_queue,
        run_callable=run_callable,
        poll_interval=0.05,
    )


def make_stubbed_job_service(
    *,
    job_queue: JobQueue | None = None,
    history_service: NullHistoryService | None = None,
    run_callable: Callable | None = None,
) -> JobService:
    """Create a JobService with StubRunner and NullHistoryService.

    Use this helper when you need a JobService that:
    - Does not spawn real worker threads
    - Does not execute real pipelines
    - Uses a no-op history service

    Args:
        job_queue: Optional pre-existing job queue. Created if None.
        history_service: Optional history service. NullHistoryService created if None.
        run_callable: Optional run callable for the stub runner.

    Returns:
        A JobService wired with StubRunner and NullHistoryService.
    """
    queue = job_queue or JobQueue()
    history = history_service or NullHistoryService()
    return JobService(
        job_queue=queue,
        runner_factory=stub_runner_factory,
        history_service=history,
        run_callable=run_callable,
    )


def make_stubbed_job_service_with_queue() -> tuple[JobService, JobQueue, NullHistoryService]:
    """Create a JobService with stubs and return all components.

    Useful for tests that need to inspect the queue or history service.

    Returns:
        Tuple of (JobService, JobQueue, NullHistoryService).
    """
    queue = JobQueue()
    history = NullHistoryService()
    service = JobService(
        job_queue=queue,
        runner_factory=stub_runner_factory,
        history_service=history,
    )
    return service, queue, history
