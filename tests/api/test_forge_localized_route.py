"""FORGE-ADETAILER-ROUTE-LATE: Forge is ready some seconds before the face/hand add-on's address answers."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
import requests

from src.api import forge_localized_route as route


class _Session:
    """A Forge that answers 404 ``misses`` times, then 200."""

    def __init__(self, misses: float) -> None:
        self.misses = misses
        self.gets = 0

    def get(self, url, **_kwargs):
        assert url == "http://forge/stablenew/v1/adetailer/localized/version"
        self.gets += 1
        status = 404 if self.gets <= self.misses else 200
        return SimpleNamespace(status_code=status, close=lambda: None)


@pytest.fixture
def clock(monkeypatch):
    now = [0.0]

    def sleep(seconds: float) -> None:
        now[0] += seconds

    monkeypatch.setattr(route, "time", SimpleNamespace(monotonic=lambda: now[0], sleep=sleep))
    return now


def _wait(session, check_cancelled=lambda: None):
    client = SimpleNamespace(base_url="http://forge", _session=session)
    return route.wait_for_localized_route(client, check_cancelled)


@pytest.mark.parametrize("misses", [0, 6])
def test_it_waits_only_as_long_as_the_address_is_missing(clock, misses) -> None:
    session = _Session(misses)
    assert _wait(session) is None
    assert (session.gets, clock[0]) == (misses + 1, float(misses))


def test_an_address_that_never_answers_gives_one_reason_within_the_bound(clock) -> None:
    reason = _wait(_Session(float("inf")))
    assert "did not appear within 30 seconds" in reason and clock[0] == 30.0


def test_a_cancel_ends_the_wait(clock) -> None:
    def cancelled() -> None:
        raise InterruptedError

    with pytest.raises(InterruptedError):
        _wait(_Session(float("inf")), cancelled)
    assert clock[0] == 0.0


def test_no_answer_at_all_is_left_to_the_job_request(clock) -> None:
    def get(url, **_kwargs):
        raise requests.ConnectionError

    assert _wait(SimpleNamespace(get=get)) is None
    assert clock[0] == 0.0
