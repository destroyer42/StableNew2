"""PHONE-LATENCY: the PC's dedicated outbox reader (hermetic: a fake gateway in memory, temp roots, no network).

A phone request reaches the PC's handler within about a second of arriving at the gateway, even while a slow publish
runs on the sync worker; the held read times out and reconnects; an older gateway is polled as before; records still
apply in order, once, with their acknowledgements.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from src.app import review_gateway_sync
from src.app.review_gateway_apply import Applied
from src.app.review_gateway_client import (
    IO_TIMEOUT,
    GatewayClient,
    GatewayUnavailable,
    PinnedHttpsTransport,
    Response,
)
from src.app.review_gateway_store import GatewaySettings, GatewaySettingsStore, SyncLedger
from src.app.review_gateway_sync import (
    ACTION_FOLLOW_INTERVAL,
    OUTBOX_WAIT,
    ReviewGatewaySync,
)
from tests.helpers.review_gateway_fakes import SECRET, FakeGateway

FINGERPRINT = "ab" * 32
LIBRARY_ID = "a" * 32
SHA = "b" * 64
GIVE_UP = 60.0  # only a give-up limit for a starved runner; a passing run never waits this long


class HoldingGateway(FakeGateway):
    """A fake gateway that holds a first-page ``wait`` outbox read until a record the PC has not read is there."""

    def __init__(self, *, holds: bool = True) -> None:
        super().__init__()
        self.features = ["outbox_wait"] if holds else []
        self.holds = holds
        self.arrived = threading.Condition()
        self.cut = False
        self.log: list[tuple[str, str, float | None]] = []  # (thread, route, wait asked)
        self.drop_next_held = False

    def request(self, method: str, path: str, **kwargs: Any) -> Response:
        split = urlsplit(path)
        query = parse_qs(split.query)
        wait = float(query["wait"][0]) if "wait" in query else None
        self.log.append((threading.current_thread().name, split.path, wait))
        if split.path == "/sync/v1/outbox" and wait and self.holds and "cursor" not in query:
            assert (
                kwargs["timeout"] >= IO_TIMEOUT + wait
            )  # the call's own timeout outlasts the hold
            deadline = time.monotonic() + wait
            with self.arrived:
                if self.drop_next_held:
                    self.drop_next_held = False
                    raise GatewayUnavailable("gateway_unreachable")  # a dropped connection
                while not self.cut and not self._unread():
                    left = deadline - time.monotonic()
                    if left <= 0:
                        break
                    self.arrived.wait(left)
                if self.cut:
                    self.cut = False
                    raise GatewayUnavailable("gateway_unreachable")
        with self.arrived:
            return super().request(method, path, **kwargs)

    def _unread(self) -> bool:
        return any(
            isinstance(r, dict) and r.get("record_id") not in self.listed for r in self.outbox
        )

    def abort(self) -> None:
        """What the PC's transport does on stop: the held read ends now."""

        with self.arrived:
            self.cut = True
            self.arrived.notify_all()

    def arrive(self, count: int = 1) -> list[dict[str, Any]]:
        """``count`` phone prepares reach the gateway now."""

        with self.arrived:
            records = [self.action(LIBRARY_ID, SHA, "fix_face") for _ in range(count)]
            self.arrived.notify_all()
        return records

    def outbox_reads(self, thread: str | None = None) -> list[float | None]:
        return [
            wait
            for name, route, wait in self.log
            if route == "/sync/v1/outbox" and (thread is None or name == thread)
        ]


def _codec_store(path: Path) -> GatewaySettingsStore:
    def xor(data: bytes) -> bytes:
        return bytes(byte ^ 0x5A for byte in data)

    return GatewaySettingsStore(path, protect=xor, unprotect=xor)


class Handled:
    """Stands in for ``RecordApplier``: when each record reached the handler, in order."""

    def __init__(self) -> None:
        self.calls: list[tuple[float, str]] = []
        self.lock = threading.Lock()

    def handle(self, raw: Any) -> Applied:
        with self.lock:
            self.calls.append((time.monotonic(), raw["record_id"]))
        return Applied(raw["record_id"], "applied", receipt={})

    def ids(self) -> list[str]:
        with self.lock:
            return [record_id for _at, record_id in self.calls]

    def at(self, record_id: str) -> float:
        with self.lock:
            return next(at for at, found in self.calls if found == record_id)


def _sync(
    tmp_path: Path, gateway: FakeGateway, handled: Handled, **options: Any
) -> ReviewGatewaySync:
    sync = ReviewGatewaySync(
        settings_store=_codec_store(tmp_path / "settings.bin"),
        ledger=SyncLedger(tmp_path / "ledger.sqlite3"),
        publisher_factory=lambda: None,
        applier=handled,  # type: ignore[arg-type]
        transport_factory=lambda _settings: gateway,
        **options,
    )
    sync.configure("192.168.1.50", FINGERPRINT, SECRET)
    return sync


def _slow_publish(started: threading.Event, release: threading.Event):
    def publish(_client: GatewayClient) -> None:
        started.set()
        release.wait(30)  # a large video upload, a catalog section waiting on the desktop, ...

    return publish


def _until(check, seconds: float = GIVE_UP) -> None:
    deadline = time.monotonic() + seconds
    while not check():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


@pytest.fixture
def handled() -> Handled:
    return Handled()


def test_a_request_reaches_the_handler_while_a_slow_publish_is_still_running(tmp_path, handled):
    """Not blocked behind a slow publish. No wall-clock race: the publish stays blocked on ``release`` until the
    end, so a request handled before then cannot have waited for it. The waits are only generous give-up limits
    for a starved runner (the old 10 s / 1 s limits failed once on Windows CI)."""

    gateway = HoldingGateway()
    sync = _sync(tmp_path, gateway, handled)
    started, release = threading.Event(), threading.Event()
    sync._publish = _slow_publish(started, release)  # type: ignore[method-assign]
    sync.start()
    try:
        assert started.wait(GIVE_UP), f"the sync worker is publishing (state {sync.status().state})"
        _until(lambda: OUTBOX_WAIT in gateway.outbox_reads("Review gateway outbox"), GIVE_UP)
        for _ in range(3):  # each one while the publish still runs
            (record,) = gateway.arrive()
            rid = record["record_id"]
            _until(lambda rid=rid: rid in handled.ids(), GIVE_UP)
            assert not release.is_set()  # handled while the publish is still blocked
            _until(lambda rid=rid: any(a["record_id"] == rid for a in gateway.acks), GIVE_UP)
        assert not release.is_set() and started.is_set()
        # The sync worker never read the outbox: records are the reader's alone.
        assert gateway.outbox_reads("Review gateway sync") == []
    finally:
        release.set()
        sync.stop(timeout=5)


def test_an_older_gateway_is_polled_and_still_answered_while_a_publish_runs(tmp_path, handled):
    gateway = HoldingGateway(holds=False)  # no outbox_wait in its health
    sync = _sync(tmp_path, gateway, handled, interval=0.2)
    started, release = threading.Event(), threading.Event()
    sync._publish = _slow_publish(started, release)  # type: ignore[method-assign]
    sync.start()
    try:
        assert started.wait(10)
        (record,) = gateway.arrive()
        arrived = time.monotonic()
        _until(lambda: record["record_id"] in handled.ids(), 5)
        assert handled.at(record["record_id"]) - arrived < 1.0
        assert gateway.outbox_reads() and all(wait is None for wait in gateway.outbox_reads())
    finally:
        release.set()
        sync.stop(timeout=5)


def test_a_held_read_times_out_and_reconnects_and_a_dropped_one_is_retried(
    tmp_path, handled, monkeypatch
):
    monkeypatch.setattr(review_gateway_sync, "OUTBOX_WAIT", 0.3)
    gateway = HoldingGateway()
    sync = _sync(tmp_path, gateway, handled, interval=0.2)
    sync._gateway_features = frozenset({"outbox_wait"})
    sync.start()
    try:
        _until(lambda: gateway.outbox_reads("Review gateway outbox").count(0.3) >= 3)
        gateway.drop_next_held = True
        _until(lambda: not gateway.drop_next_held)
        (record,) = gateway.arrive()
        _until(lambda: record["record_id"] in handled.ids(), 5)
        assert handled.ids().count(record["record_id"]) == 1
    finally:
        sync.stop(timeout=5)


def test_stop_ends_a_held_read_at_once(tmp_path, handled):
    gateway = HoldingGateway()
    sync = _sync(tmp_path, gateway, handled)
    sync._publish = lambda _client: None  # type: ignore[method-assign]
    sync.start()
    _until(lambda: OUTBOX_WAIT in gateway.outbox_reads("Review gateway outbox"))
    time.sleep(0.1)
    began = time.monotonic()
    sync.stop(timeout=5)
    assert time.monotonic() - began < 2.0
    assert sync._reader is not None and not sync._reader.is_alive()


def test_records_apply_in_order_and_once_while_both_workers_run(tmp_path, handled):
    gateway = HoldingGateway()
    sync = _sync(tmp_path, gateway, handled, interval=0.05)
    sync._publish = lambda _client: time.sleep(0.02)  # type: ignore[method-assign]
    sync.start()
    try:
        sent: list[str] = []
        for burst in (1, 5, 2, 7, 1, 4):
            sent += [record["record_id"] for record in gateway.arrive(burst)]
            time.sleep(0.03)
        _until(lambda: len(handled.ids()) >= len(sent), 10)
        time.sleep(0.3)  # anything applied twice would show now
        assert handled.ids() == sent
        acknowledged = [ack["record_id"] for ack in gateway.acks]
        assert acknowledged == sent
        assert gateway.outbox == []
    finally:
        sync.stop(timeout=5)


def test_run_cycle_reads_the_outbox_only_without_the_reader(tmp_path, handled):
    """The hermetic tests and an unstarted worker keep today's behaviour: the full cycle reads the outbox."""

    gateway = HoldingGateway()
    sync = _sync(tmp_path, gateway, handled)
    sync._publish = lambda _client: None  # type: ignore[method-assign]
    (record,) = gateway.arrive()
    sync.run_cycle()
    assert handled.ids() == [record["record_id"]]
    assert gateway.outbox_reads() == [None]  # the cycle's read is never held


def _reader_clock(tmp_path, gateway, handled):
    now = [100.0]
    sync = _sync(tmp_path, gateway, handled, monotonic=lambda: now[0])
    return sync, now


def test_the_reader_paces_itself(tmp_path, handled):
    gateway = HoldingGateway(holds=False)  # answers every read at once, whatever it asks
    sync, now = _reader_clock(tmp_path, gateway, handled)
    # Before any health reply it polls, as the full cycle did.
    assert sync.read_outbox() == review_gateway_sync.SYNC_INTERVAL
    assert gateway.outbox_reads() == [None]
    sync._gateway_features = frozenset({"outbox_wait"})
    gateway.arrive()
    assert sync.read_outbox() == 0.0  # a read that brought records is followed at once
    # An empty read that came back at once did not wait (a gateway that ignores it): the next is a second later.
    assert sync.read_outbox() == ACTION_FOLLOW_INTERVAL
    now[0] += 30.0
    assert gateway.outbox_reads()[1:] == [OUTBOX_WAIT, OUTBOX_WAIT]


def test_a_waiting_request_is_asked_again_soon(tmp_path, monkeypatch):
    """A request that waits for the PC (RG-160) or an update under way: the next held read is short."""

    class Waits(Handled):
        def handle(self, raw: Any) -> Applied:
            super().handle(raw)
            return Applied(raw["record_id"], review_gateway_sync.IN_PROGRESS)

    gateway = HoldingGateway()
    sync = _sync(tmp_path, gateway, Waits())
    sync._gateway_features = frozenset({"outbox_wait"})
    asked: list[float | None] = []

    def outbox(_client, cursor, limit=100, *, wait=None):
        asked.append(wait)
        return {
            "schema_version": "stablenew.review-gateway-sync.v1",
            "type": "outbox_page",
            "records": gateway.arrive() if len(asked) == 1 else [],
            "next_cursor": None,
        }

    monkeypatch.setattr(GatewayClient, "outbox", outbox)
    sync.read_outbox()
    sync.read_outbox()
    assert asked == [OUTBOX_WAIT, review_gateway_sync.SYNC_INTERVAL]


def test_the_client_asks_for_the_wait_on_the_first_page_only():
    calls: list[tuple[str, float]] = []

    class Transport:
        def request(self, method, path, *, headers, body, timeout, limit):
            calls.append((path, timeout))
            return Response(
                200,
                b'{"schema_version":"stablenew.review-gateway-sync.v1","type":"outbox_page","records":[],'
                b'"next_cursor":null}',
            )

    client = GatewayClient(Transport(), SECRET)
    client.outbox(None, 100, wait=25)
    client.outbox("17", 100, wait=25)
    client.outbox(None, 100)
    (first, timeout_first), (second, timeout_second), (third, timeout_third) = calls
    assert "wait=25" in first and timeout_first == IO_TIMEOUT + 25
    assert "wait" not in second and timeout_second == IO_TIMEOUT
    assert "wait" not in third and timeout_third == IO_TIMEOUT


def test_the_transport_can_cut_its_requests_short():
    transport = PinnedHttpsTransport(GatewaySettings.build("192.168.1.50", FINGERPRINT, SECRET))
    transport.abort()  # nothing in flight: nothing to do
    shut: list[int] = []

    class Sock:
        def shutdown(self, how: int) -> None:
            shut.append(how)

    class Connection:
        sock = Sock()

    transport._open.add(Connection())  # type: ignore[arg-type]
    transport.abort()
    assert len(shut) == 1
    with pytest.raises(GatewayUnavailable):  # nothing is sent after a stop
        transport.request("GET", "/sync/v1/health", headers={}, body=None, timeout=1, limit=10)


def test_closing_the_app_does_not_log_the_gateway_as_offline(tmp_path, handled, caplog):
    """PHONE-STUCK: every close logged "outbox read paused: offline" (the stop cutting the held read), which was
    then read as a reader that never came back after a start."""

    gateway = HoldingGateway()
    sync = _sync(tmp_path, gateway, handled)
    sync._publish = lambda _client: None  # type: ignore[method-assign]
    with caplog.at_level("INFO", logger="src.app.review_gateway_sync"):
        sync.start()
        try:
            _until(lambda: OUTBOX_WAIT in gateway.outbox_reads("Review gateway outbox"))
        finally:
            sync.stop(timeout=5)
    assert not sync._reader_running()
    assert "outbox read paused" not in caplog.text


def test_answered_requests_are_logged_with_timings_only(tmp_path, handled, caplog):
    gateway = HoldingGateway()
    sync = _sync(tmp_path, gateway, handled)
    sync._publish = lambda _client: None  # type: ignore[method-assign]
    (record,) = gateway.arrive()
    with caplog.at_level("INFO", logger="src.app.review_gateway_sync"):
        sync.run_cycle()
    lines = [r.getMessage() for r in caplog.records if "answered a phone" in r.getMessage()]
    assert len(lines) == 1
    assert "action request (prepare, applied)" in lines[0]
    assert (
        record["record_id"] not in lines[0]
        and LIBRARY_ID not in lines[0]
        and "fix_face" not in lines[0]
    )
