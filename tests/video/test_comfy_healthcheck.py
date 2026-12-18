from __future__ import annotations

import pytest
import requests

from src.video.comfy_healthcheck import (
    ComfyHealthCheckTimeout,
    validate_comfy_health,
    wait_for_comfy_ready,
)


class _Response:
    def __init__(self, status_code: int, payload):
        self.status_code = status_code
        self._payload = payload

    def json(self):
        return self._payload


def test_wait_for_comfy_ready_succeeds_when_required_endpoints_are_ready(monkeypatch) -> None:
    responses = {
        "http://127.0.0.1:8188/system_stats": _Response(200, {"devices": []}),
        "http://127.0.0.1:8188/object_info": _Response(200, {"LTXLoader": {}}),
    }

    monkeypatch.setattr(
        "src.video.comfy_healthcheck.requests.get",
        lambda url, timeout: responses[url],
    )

    assert wait_for_comfy_ready("http://127.0.0.1:8188", timeout=0.1, poll_interval=0.01) is True


@pytest.mark.parametrize(
    ("system_ready", "expected_paths", "expected_summary"),
    [
        (
            [True, True, True],
            ["/system_stats", "/object_info"] * 3,
            "last_failed_path=/object_info; /system_stats attempts=3 successes=3; "
            "/object_info attempts=3 successes=0",
        ),
        (
            [False, False, False],
            ["/system_stats"] * 3,
            "last_failed_path=/system_stats; /system_stats attempts=3 successes=0; "
            "/object_info attempts=0 successes=0",
        ),
        (
            [True, False, True],
            ["/system_stats", "/object_info", "/system_stats", "/system_stats", "/object_info"],
            "last_failed_path=/object_info; /system_stats attempts=3 successes=2; "
            "/object_info attempts=2 successes=0",
        ),
        (
            [True, True, False],
            ["/system_stats", "/object_info"] * 2 + ["/system_stats"],
            "last_failed_path=/system_stats; /system_stats attempts=3 successes=2; "
            "/object_info attempts=2 successes=0",
        ),
    ],
)
def test_wait_for_comfy_ready_timeout_probe_diagnostics(
    monkeypatch, system_ready, expected_paths, expected_summary
) -> None:
    clock = [0.0]
    calls = []
    readiness = iter(system_ready)

    def sleep(delay):
        assert delay == 1.0
        clock[0] += delay

    def fake_get(url, timeout):
        assert timeout == 3.0
        calls.append(url.removeprefix("http://private-host:8188"))
        if url.endswith("/system_stats"):
            if next(readiness):
                return _Response(200, {"devices": []})
        raise requests.ReadTimeout("original read timeout")

    monkeypatch.setattr("src.video.comfy_healthcheck.requests.get", fake_get)
    monkeypatch.setattr("src.video.comfy_healthcheck.time.monotonic", lambda: clock[0])
    monkeypatch.setattr("src.video.comfy_healthcheck.time.sleep", sleep)

    with pytest.raises(ComfyHealthCheckTimeout) as exc_info:
        wait_for_comfy_ready("http://private-host:8188", timeout=3.0, poll_interval=1.0)

    assert str(exc_info.value) == (
        "ComfyUI did not become ready within allotted time: original read timeout "
        f"[{expected_summary}]"
    )
    assert calls == expected_paths
    assert clock[0] == 3.0


def test_wait_for_comfy_ready_zero_timeout_has_no_probes(monkeypatch) -> None:
    def unexpected_get(*args, **kwargs):
        pytest.fail("zero timeout must not issue a request")

    monkeypatch.setattr("src.video.comfy_healthcheck.requests.get", unexpected_get)
    monkeypatch.setattr("src.video.comfy_healthcheck.time.monotonic", lambda: 0.0)

    with pytest.raises(ComfyHealthCheckTimeout) as exc_info:
        wait_for_comfy_ready("http://private-host:8188", timeout=0.0)

    assert str(exc_info.value) == (
        "ComfyUI did not become ready within allotted time "
        "[last_failed_path=None; /system_stats attempts=0 successes=0; "
        "/object_info attempts=0 successes=0]"
    )


def test_validate_comfy_health_reports_endpoint_failures(monkeypatch) -> None:
    def fake_get(url, timeout):
        if url.endswith("/system_stats"):
            return _Response(200, {"devices": []})
        return _Response(404, {"detail": "missing"})

    monkeypatch.setattr("src.video.comfy_healthcheck.requests.get", fake_get)

    report = validate_comfy_health("http://127.0.0.1:8188", timeout=0.05)

    assert report["healthy"] is False
    assert report["system_stats_ok"] is True
    assert report["object_info_ok"] is False
