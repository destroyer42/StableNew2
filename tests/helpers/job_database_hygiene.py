"""Shared test environments close the job database they open (TEST-REPO-CLOSE).

A database left to the garbage collector holds file descriptors until then; see ``descriptor_hygiene``. The fixture is
imported by ``tests/conftest.py``, so it is set up before a test's own fixtures and runs after their teardown.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from src.queue.job_repository import JobRepository

_OPENED: list[JobRepository] = []


def closed_after_test(repository: JobRepository) -> JobRepository:
    """Close ``repository`` when the running test has ended. Not for one a wider-scoped fixture keeps."""

    _OPENED.append(repository)
    return repository


@pytest.fixture(autouse=True)
def close_shared_job_databases() -> Iterator[None]:
    yield
    while _OPENED:
        _OPENED.pop().close()
