"""FORGE-REQUEST-GUARD: StableNew says so when Forge's guard is not active. No request leaves the process."""

from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests

from src.api import forge_request_guard_check as check

BASE = "http://127.0.0.1:7871"


def _answer(monkeypatch, status, headers):
    calls: list = []

    def get(url, **kwargs):
        calls.append((url, kwargs))
        return SimpleNamespace(status_code=status, headers=headers)

    monkeypatch.setattr(check.requests, "get", get)
    return calls


def test_the_guards_own_refusal_is_the_only_pass(monkeypatch):
    calls = _answer(monkeypatch, 403, {check.GUARD_HEADER: "1"})

    assert check.request_guard_warning(BASE) is None
    [(url, kwargs)] = calls
    assert url.startswith(BASE + "/stablenew/v1/") and kwargs["headers"] == {
        "Sec-Fetch-Site": "cross-site"
    }


@pytest.mark.parametrize(
    "status, headers", [(200, {}), (404, {}), (403, {}), (200, {check.GUARD_HEADER: "1"})]
)
def test_any_other_answer_warns(monkeypatch, status, headers):
    _answer(monkeypatch, status, headers)

    assert check.request_guard_warning(BASE) == check.NOT_ACTIVE


def test_no_answer_is_not_taken_as_a_pass(monkeypatch):
    def get(*_args, **_kwargs):
        raise requests.ConnectionError("down")

    monkeypatch.setattr(check.requests, "get", get)
    assert check.request_guard_warning(BASE) == check.NOT_CONFIRMED


@pytest.mark.parametrize("warning", [None, check.NOT_ACTIVE])
def test_the_warning_reaches_the_log_and_the_status_line(monkeypatch, warning):
    monkeypatch.setattr(check, "request_guard_warning", lambda: warning)
    log: list = []
    status: list = []
    tasks = SimpleNamespace(submit=lambda _key, work, *, on_result, on_error: on_result(work()))

    check.submit_request_guard_check(
        SimpleNamespace(
            _append_log=log.append, _update_status=status.append, _background_tasks=tasks
        )
    )

    assert status == ([warning] if warning else [])
    assert log == ([f"[webui] WARNING: {warning}"] if warning else [])


def test_a_check_that_breaks_warns_too():
    status: list = []
    tasks = SimpleNamespace(
        submit=lambda _key, _work, *, on_result, on_error: on_error(ValueError("settings"))
    )

    check.submit_request_guard_check(
        SimpleNamespace(
            _append_log=lambda _t: None, _update_status=status.append, _background_tasks=tasks
        )
    )

    assert status == [check.NOT_CONFIRMED]


def test_both_sides_name_the_same_header():
    script = (
        Path(__file__).resolve().parents[2]
        / "tools/forge_extensions/stablenew-adetailer-local/scripts/stablenew_request_guard.py"
    ).read_text(encoding="utf-8")
    assert (
        re.search(r'^GUARD_HEADER = "(.+)"$', script, re.MULTILINE).group(1) == check.GUARD_HEADER
    )
