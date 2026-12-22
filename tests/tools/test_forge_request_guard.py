"""FORGE-REQUEST-GUARD: the companion's guard, driven in one process as ASGI (no socket, no running Forge)."""

from __future__ import annotations

import asyncio
import importlib.util
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest
import requests
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import Route, WebSocketRoute

SOURCE = (
    Path(__file__).resolve().parents[2]
    / "tools/forge_extensions/stablenew-adetailer-local/scripts/stablenew_request_guard.py"
)
PORT = 7871
OWN = f"127.0.0.1:{PORT}"


@pytest.fixture
def guard(monkeypatch):
    callbacks: list = []
    modules = ModuleType("modules")
    modules.script_callbacks = SimpleNamespace(on_app_started=callbacks.append)
    options = ModuleType("modules.shared_cmd_options")
    options.cmd_opts = SimpleNamespace(port=PORT, disable_extension_access=False)
    monkeypatch.setitem(sys.modules, "modules", modules)
    monkeypatch.setitem(sys.modules, "modules.shared_cmd_options", options)
    spec = importlib.util.spec_from_file_location("stablenew_request_guard_under_test", SOURCE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.registered = callbacks
    return module


def _call(app, headers, *, method="GET", kind="http"):
    sent: list = []

    async def receive():
        return (
            {"type": "websocket.connect"}
            if kind == "websocket"
            else {"type": "http.request", "body": b"{}"}
        )

    async def send(message):
        sent.append(message)

    scope = {
        "type": kind,
        "method": method,
        "path": "/ws" if kind == "websocket" else "/work",
        "query_string": b"",
        "headers": [(k.lower().encode(), v.encode()) for k, v in headers],
    }
    asyncio.run(app(scope, receive, send))
    return sent


def _forge(module, *, demo=None):
    """An app that has already answered a request, as Forge's has when its extensions' callbacks run."""

    served: list = []

    async def work(_request):
        served.append("http")
        return PlainTextResponse("done")

    async def ws(socket):
        served.append("websocket")
        await socket.accept()
        await socket.close()

    app = Starlette(
        routes=[Route("/work", work, methods=["GET", "POST"]), WebSocketRoute("/ws", ws)]
    )
    assert _call(app, [("Host", "elsewhere.test")])[0]["status"] == 200
    served.clear()
    [callback] = module.registered
    callback(demo, app)
    return app, served


@pytest.mark.parametrize("method", ["GET", "POST"])
def test_stablenews_own_client_passes(guard, method):
    # The headers the client really builds, not a hand-written list.
    prepared = requests.Session().prepare_request(
        requests.Request(method, f"http://{OWN}/work", json={"a": 1})
    )
    assert "Origin" not in prepared.headers and "Sec-Fetch-Site" not in prepared.headers
    app, served = _forge(guard)

    sent = _call(app, [("Host", OWN), *prepared.headers.items()], method=method)

    assert sent[0]["status"] == 200 and served == ["http"]


@pytest.mark.parametrize("host", [OWN, f"localhost:{PORT}"])
@pytest.mark.parametrize("site", ["same-origin", "none"])
def test_forges_own_page_passes(guard, host, site):
    app, served = _forge(guard)
    headers = [("Host", host), ("Sec-Fetch-Site", site)]

    assert _call(app, headers)[0]["status"] == 200
    assert _call(app, [*headers, ("Origin", f"http://{host}")], method="POST")[0]["status"] == 200
    assert (
        _call(app, [*headers, ("Origin", f"http://{host}")], kind="websocket")[0]["type"]
        == "websocket.accept"
    )
    assert served == ["http", "http", "websocket"]


@pytest.mark.parametrize(
    "headers",
    [
        [("Host", OWN), ("Origin", "null")],
        [("Host", OWN), ("Origin", "https://elsewhere.test")],
        [("Host", OWN), ("Origin", "http://127.0.0.1:9999")],
        [("Host", OWN), ("Origin", f"http://{OWN}"), ("Origin", "null")],
        [("Host", OWN), ("Sec-Fetch-Site", "cross-site")],
        [("Host", f"elsewhere.test:{PORT}")],
        [("Host", f"elsewhere.test:{PORT}"), ("Origin", f"http://elsewhere.test:{PORT}")],
        [("Host", "127.0.0.1:9999")],
        [("Host", "127.0.0.1")],
        [("Host", OWN), ("Host", "elsewhere.test")],
        [],
    ],
)
def test_everything_else_is_refused_before_forge_sees_it(guard, headers):
    app, served = _forge(guard)

    for method in ("GET", "POST", "OPTIONS"):
        start = _call(app, headers, method=method)[0]
        names = {name for name, _ in start["headers"]}
        assert start["status"] == 403
        assert guard.GUARD_HEADER.lower().encode() in names
        assert not any(name.startswith(b"access-control-") for name in names)
    assert _call(app, headers, kind="websocket") == [{"type": "websocket.close", "code": 1008}]
    assert served == []


def test_the_port_forge_really_listens_on_wins(guard):
    app, _ = _forge(guard, demo=SimpleNamespace(server_port=7999))

    assert _call(app, [("Host", "127.0.0.1:7999")])[0]["status"] == 200
    assert _call(app, [("Host", OWN)])[0]["status"] == 403


def test_an_unknown_port_refuses_every_request(guard):
    guard.cmd_opts.port = None
    app, served = _forge(guard)

    assert _call(app, [("Host", OWN)])[0]["status"] == 403
    assert served == []


def test_a_guard_that_cannot_start_refuses_every_request(guard, monkeypatch, capsys):
    def broken(_self):
        raise RuntimeError("no stack")

    served_by: list = []
    app = Starlette(routes=[Route("/work", lambda _r: served_by.append(1))])
    app.middleware_stack = app.router
    monkeypatch.setattr(Starlette, "build_middleware_stack", broken)
    guard.install_guard(None, app)

    assert _call(app, [("Host", OWN)])[0]["status"] == 403
    assert served_by == []
    assert "refuses every request" in capsys.readouterr().out


def test_a_request_that_cannot_be_checked_is_refused(guard, monkeypatch):
    app, served = _forge(guard)

    def broken(*_args):
        raise ValueError("unreadable")

    monkeypatch.setattr(guard, "refusal_reason", broken)
    assert _call(app, [("Host", OWN)])[0]["status"] == 403
    assert served == []


def test_the_guard_survives_a_later_rebuild_of_the_stack(guard):
    app, served = _forge(guard)
    app.middleware_stack = None

    assert _call(app, [("Host", OWN), ("Origin", "null")])[0]["status"] == 403
    assert served == []


def test_extension_actions_are_off_as_soon_as_the_script_loads(guard):
    assert guard.cmd_opts.disable_extension_access is True
