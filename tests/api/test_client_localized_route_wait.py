"""FORGE-ADETAILER-ROUTE-LATE: Forge is ready some seconds before the face/hand add-on's address answers."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.api import client as client_module
from src.api.client import LOCALIZED_ADETAILER_SCHEMA, SDWebUIClient

PAYLOAD = {"schema": LOCALIZED_ADETAILER_SCHEMA}


class _Response:
    def __init__(self, status: int) -> None:
        self.status_code = status
        self.headers: dict[str, str] = {}
        self.text = ""

    def json(self):
        return {"image": "abc", "seed": 1}

    def raise_for_status(self) -> None:
        assert self.status_code == 200

    def close(self) -> None:
        pass


class _Forge:
    """Answers 404 ``misses`` times on every address it is asked for, then 200."""

    def __init__(self, misses: float) -> None:
        self.misses = misses
        self.gets = 0
        self.posts = 0

    def get(self, url, **_kwargs):
        assert url.endswith("/stablenew/v1/adetailer/localized/version")
        self.gets += 1
        return _Response(404 if self.gets <= self.misses else 200)

    def request(self, method, url, **_kwargs):
        assert method == "POST" and self.gets > self.misses
        self.posts += 1
        return _Response(200)


@pytest.fixture
def clock(monkeypatch):
    now = [0.0]

    def sleep(seconds: float) -> None:
        now[0] += seconds

    monkeypatch.setattr(
        client_module, "time", SimpleNamespace(monotonic=lambda: now[0], sleep=sleep, time=sleep)
    )
    return now


def _client(monkeypatch, forge: _Forge) -> SDWebUIClient:
    client = SDWebUIClient()
    monkeypatch.setattr(client, "_session", forge)

    class _Context:
        def __init__(self, method, endpoint, **_kwargs) -> None:
            self.args = (method.upper(), client.base_url + endpoint)

        def __enter__(self):
            return forge.request(*self.args)

        def __exit__(self, *_exc) -> None:
            pass

    monkeypatch.setattr(client, "_request_context", _Context)
    return client


def test_the_job_waits_for_a_late_address_and_is_sent_once(monkeypatch, clock) -> None:
    forge = _Forge(misses=6)
    result = _client(monkeypatch, forge).adetailer_localized(PAYLOAD)
    assert result["images"] == ["abc"]
    assert (forge.gets, forge.posts, clock[0]) == (7, 1, 6.0)


def test_an_address_that_answers_costs_no_wait(monkeypatch, clock) -> None:
    forge = _Forge(misses=0)
    _client(monkeypatch, forge).adetailer_localized(PAYLOAD)
    assert (forge.gets, forge.posts, clock[0]) == (1, 1, 0.0)


def test_an_address_that_never_answers_fails_with_one_reason_and_sends_nothing(
    monkeypatch, clock
) -> None:
    forge = _Forge(misses=float("inf"))
    outcome = _client(monkeypatch, forge).generate_images(stage="adetailer", payload=PAYLOAD)
    assert "face and hand add-on did not appear within 30 seconds" in outcome.error.message
    assert forge.posts == 0 and clock[0] == 30.0
