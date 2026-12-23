"""PHONE-NOTIFY: the PC reads how many phones get notifications and switches them for all, over a fake gateway."""

from __future__ import annotations

import pytest

from src.app.review_gateway_store import SyncLedger
from src.app.review_gateway_sync import PUSH_FEATURE, PUSH_READ_SECONDS
from tests.app.test_phone_update_toggle import _sync
from tests.helpers.review_gateway_fakes import FakeGateway

ROUTE = "/sync/v1/push"


@pytest.fixture
def rig(tmp_path):
    gateway = FakeGateway()
    gateway.features = [PUSH_FEATURE]
    gateway.push_phones = 2
    ledger = SyncLedger(tmp_path / "ledger.sqlite3")
    yield _sync(tmp_path, gateway, ledger), gateway
    ledger.close()


def shown(sync):
    status = sync.status()
    return status.notified_phones, status.notify_allowed, status.notify_wanted


def asked(gateway) -> list[str]:
    return [method for method, path in gateway.calls if path == ROUTE]


def test_the_count_is_read_now_and_then_and_a_change_goes_out_at_once(rig) -> None:
    sync, gateway = rig
    assert shown(sync) == (None, True, None)
    sync.run_cycle()
    sync.run_cycle()
    assert shown(sync) == (2, True, None) and asked(gateway) == ["GET"]

    sync.set_notifications(False)
    assert shown(sync) == (2, True, False)  # said as waiting, not as done
    sync.run_cycle()
    assert shown(sync) == (2, False, None) and gateway.push_changes == [False]

    gateway.push_phones = 3
    sync._monotonic.now += PUSH_READ_SECONDS
    sync.run_cycle()
    assert shown(sync) == (3, False, None) and asked(gateway) == ["GET", "POST", "GET"]


def test_a_change_waits_while_the_gateway_is_away(rig) -> None:
    sync, gateway = rig
    sync.run_cycle()
    sync.set_notifications(False)
    gateway.fail_next = 503
    sync.run_cycle()
    assert shown(sync) == (2, True, False)
    sync.run_cycle()
    assert shown(sync) == (2, False, None)


@pytest.mark.parametrize("features", [None, [], [PUSH_FEATURE]], ids=["no list", "older", "404"])
def test_an_older_gateway_shows_nothing_and_the_rest_goes_on(rig, features) -> None:
    sync, gateway = rig
    gateway.features, gateway.push_phones = features, None
    sync.set_notifications(False)
    sync.run_cycle()
    assert shown(sync) == (None, True, None)
    assert sync.status().state == "idle"
    assert bool(asked(gateway)) == bool(features)


def test_another_gateway_is_asked_anew(rig) -> None:
    sync, gateway = rig
    sync.run_cycle()
    sync.forget()
    assert shown(sync) == (None, True, None)
