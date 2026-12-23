"""COMFY-REQUEST-GUARD: ComfyUI answers local requests only, and StableNew says so when that is not active.

The guard runs in a small aiohttp server on a free port, built in ComfyUI's order (application, node files, routes,
port).  No test starts or contacts a ComfyUI.
"""

from __future__ import annotations

import asyncio
import http.client
import logging
import re
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest
import requests

from src.video import comfy_process_manager as manager_mod
from src.video import comfy_request_guard_check as check
from src.video.comfy_healthcheck import probe_comfy_endpoint
from src.video.comfy_process_manager import ComfyProcessConfig, ComfyProcessManager
from src.video.owned_comfy_nodes import load_owned_nodes
from tests.helpers.owned_comfy_node import OWNED_NODES, load_owned_node

GUARD = OWNED_NODES / check.GUARD_FILE
INSTALLED = {check.GUARD_FILE: "0" * 64}
FOREIGN = "somewhere.example"


def _load_guard(monkeypatch, app):
    server = ModuleType("server")
    server.PromptServer = SimpleNamespace(instance=SimpleNamespace(app=app))
    monkeypatch.setitem(sys.modules, "server", server)
    return load_owned_node(GUARD, monkeypatch)


# ------------------------------------------------------------------ the guard, over real sockets


def _serve(monkeypatch, tmp_path: Path, work, *, guarded: bool = True):
    """Run ``work(port)`` in a thread against the small server; return its result and the paths that were handled."""

    web = pytest.importorskip("aiohttp.web")
    handled: list[str] = []

    @web.middleware
    async def inner(request, handler):  # stands for ComfyUI's own middlewares
        handled.append(request.path)
        return await handler(request)

    async def page(_request):
        return web.Response(text="page")

    async def object_info(_request):
        return web.json_response({"KSampler": {}})

    async def stats(_request):
        return web.json_response({"system": {}, "devices": []})

    async def socket_route(request):
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        await ws.close()
        return ws

    async def main():
        app = web.Application(middlewares=[inner])
        if guarded:
            _load_guard(monkeypatch, app)
        internal = web.Application()
        internal.router.add_get("/logs", page)
        app.add_subapp("/internal", internal)
        app.router.add_get("/", page)
        app.router.add_post("/prompt", page)
        app.router.add_get("/system_stats", stats)
        app.router.add_get("/object_info", object_info)
        app.router.add_get("/ws", socket_route)
        (tmp_path / "a.txt").write_text("static", encoding="utf-8")
        app.router.add_static("/static", tmp_path)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        try:
            site = web.TCPSite(runner, "127.0.0.1", 0)
            await site.start()
            port = site._server.sockets[0].getsockname()[1]
            return await asyncio.to_thread(work, port)
        finally:
            await runner.cleanup()

    return asyncio.run(main()), handled


def _request(port: int, path: str, host: str | None, *, method: str = "GET", headers=()):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        connection.putrequest(method, path, skip_host=True)
        for name, value in ([("Host", host)] if host is not None else []) + list(headers):
            connection.putheader(name, value)
        connection.endheaders()
        response = connection.getresponse()
        return response.status, response.getheader(check.GUARD_HEADER)
    finally:
        connection.close()


_UPGRADE = (
    ("Upgrade", "websocket"),
    ("Connection", "Upgrade"),
    ("Sec-WebSocket-Version", "13"),
    ("Sec-WebSocket-Key", "AAAAAAAAAAAAAAAAAAAAAA=="),
)
_ROUTES = [
    ("GET", "/", (), 200),
    ("POST", "/prompt", (), 200),
    ("GET", "/internal/logs", (), 200),
    ("GET", "/static/a.txt", (), 200),
    ("GET", "/no-such-page", (), 404),
    ("OPTIONS", "/prompt", (), 405),
    ("GET", "/ws", _UPGRADE, 101),
]


def test_every_route_and_the_websocket_answer_only_a_local_host(monkeypatch, tmp_path) -> None:
    def work(port):
        return [
            (
                _request(port, path, f"127.0.0.1:{port}", method=method, headers=headers),
                _request(port, path, f"{FOREIGN}:{port}", method=method, headers=headers),
            )
            for method, path, headers, _status in _ROUTES
        ]

    answers, handled = _serve(monkeypatch, tmp_path, work)

    assert [local for local, _ in answers] == [(status, None) for *_, status in _ROUTES]
    assert [foreign for _, foreign in answers] == [(403, "1")] * len(_ROUTES)
    assert len(handled) == len(_ROUTES)  # a refused request reaches nothing behind the guard


def test_which_hosts_are_local(monkeypatch, tmp_path) -> None:
    local = ["127.0.0.1", "127.0.0.1:8188", "localhost", "LocalHost:1", "[::1]", "[::1]:8188"]
    foreign = [
        FOREIGN,
        f"127.0.0.1.{FOREIGN}",
        f"localhost.{FOREIGN}:8188",
        "192.168.1.5:8188",
        "0.0.0.0:8188",
        "",
        None,
    ]

    def work(port):
        return [_request(port, "/", host)[0] for host in local + foreign]

    statuses, _ = _serve(monkeypatch, tmp_path, work)

    assert statuses[: len(local)] == [200] * len(local)
    assert all(status in (400, 403) for status in statuses[len(local) :])
    assert statuses[len(local) : len(local) + 5] == [403] * 5


def test_stablenews_client_and_comfyuis_own_page_work_as_before(monkeypatch, tmp_path) -> None:
    def work(port):
        base = f"http://127.0.0.1:{port}"
        own_page = {"Origin": base, "Sec-Fetch-Site": "same-origin"}
        return (
            probe_comfy_endpoint(base, timeout=10),
            requests.post(f"{base}/prompt", json={}, headers=own_page, timeout=10).status_code,
            check.request_guard_warning(base, INSTALLED),
        )

    result, _ = _serve(monkeypatch, tmp_path, work)

    assert result == ("healthy", 200, None)


def test_a_comfyui_without_the_guard_is_reported(monkeypatch, tmp_path) -> None:
    def work(port):
        return check.request_guard_warning(f"http://127.0.0.1:{port}", INSTALLED)

    warning, _ = _serve(monkeypatch, tmp_path, work, guarded=False)

    assert warning == check.NOT_ACTIVE


# ------------------------------------------------------------------ what StableNew says


def test_the_guard_is_a_listed_file_and_both_sides_name_the_same_header() -> None:
    assert check.GUARD_FILE in load_owned_nodes()
    header = re.search(r'^GUARD_HEADER = "(.+)"$', GUARD.read_text(encoding="utf-8"), re.MULTILINE)
    assert header is not None and header.group(1) == check.GUARD_HEADER


@pytest.mark.parametrize(
    "status, headers", [(200, {}), (403, {}), (200, {check.GUARD_HEADER: "1"})]
)
def test_only_the_guards_own_refusal_passes(monkeypatch, status, headers) -> None:
    answer = SimpleNamespace(status_code=status, headers=headers)
    monkeypatch.setattr(check.requests, "get", lambda *_a, **_k: answer)
    assert check.request_guard_warning("http://127.0.0.1:1", INSTALLED) == check.NOT_ACTIVE


def test_a_missing_file_is_reported_without_a_request_and_no_answer_is_not_a_pass(
    monkeypatch,
) -> None:
    def get(*_args, **_kwargs):
        raise requests.ConnectionError("down")

    monkeypatch.setattr(check.requests, "get", get)
    assert check.request_guard_warning("http://127.0.0.1:1", {}) == check.NOT_ACTIVE
    assert check.request_guard_warning("http://127.0.0.1:1", INSTALLED) == check.NOT_CONFIRMED


def test_comfyui_starts_without_the_guard_and_one_warning_is_logged_per_launch(
    monkeypatch, caplog
) -> None:
    class Managed:
        contained, pid = True, 1
        stdout_tail = stderr_tail = staticmethod(list)

        def __init__(self, *_args, **_kwargs) -> None:
            self.code = None
            self.process = SimpleNamespace(poll=lambda: self.code, pid=1)

        def start(self):
            return self.process

        def stop(self, **_kwargs) -> None:
            self.code = 0

        def is_running(self) -> bool:
            return self.code is None

    monkeypatch.setattr(manager_mod, "install_owned_nodes", lambda *_a: {})
    monkeypatch.setattr(manager_mod, "wait_for_comfy_ready", lambda *_a, **_k: True)
    monkeypatch.setattr(manager_mod, "_GLOBAL_COMFY_PROCESS_MANAGER", None)
    monkeypatch.setattr(ComfyProcessManager, "_start_exit_watch", lambda *_a: None)
    manager = ComfyProcessManager(ComfyProcessConfig(command=["wrapper"]), process_factory=Managed)

    def warnings() -> int:
        return [record.getMessage() for record in caplog.records].count(check.NOT_ACTIVE)

    with caplog.at_level(logging.WARNING):
        assert manager.ensure_running() and manager.ensure_running()
        assert warnings() == 1
        manager.stop()
        assert manager.ensure_running()
        assert warnings() == 2
        manager.stop()
