"""LAUNCH-UPDATE-1: the desktop Update control (Tk side only; the service is a fake)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from src.app import live_update as lu
from src.app.live_update_service import LiveUpdateService
from src.gui import live_update_dialog as ui

OLD = "a" * 40
NEW = "b" * 40


class FakeService:
    def __init__(self, tmp_path) -> None:
        self.store = lu.LiveUpdateStore(tmp_path)
        self.exit_requested = False
        self.remote = False
        self.updates: list[str] = []

    def last_result(self):
        return None

    def allow_remote(self) -> bool:
        return self.remote

    def set_allow_remote(self, allowed: bool) -> None:
        self.remote = allowed

    def check(self):
        return lu.Preflight(True, "", OLD, NEW, commits_ahead=2)

    def update(self, *, source, expected_sha, record_id=None):
        self.updates.append(source)
        return SimpleNamespace(status="restarting", old_sha=OLD, target_sha=NEW)

    def mark_started(self, head):
        return True

    def collect_result(self):
        return None


def test_receipt_text():
    assert ui.describe(None) == "No update has run yet."
    assert ui.describe(
        {"status": "applied", "old_sha": OLD, "new_sha": NEW, "finished_at": "T"}
    ).startswith("Updated aaaaaaaaaa -> bbbbbbbbbb")
    refused = ui.describe({"status": "refused", "reason": "rolled_back", "finished_at": "T"})
    assert "moved back" in refused
    assert "2 commit(s)" in ui.describe_check(lu.Preflight(True, "", OLD, NEW, commits_ahead=2))
    assert ui.describe_check(lu.Preflight(False, lu.DIRTY_CHECKOUT, OLD, "")).startswith(
        "The checkout has"
    )


def test_tick_closes_the_app_once_when_the_service_asks(tk_root, tmp_path):
    exits: list[str] = []
    service = FakeService(tmp_path)
    control = ui.LiveUpdateControl(tk_root, service, exits.append, lambda: OLD)

    control._tick()
    assert exits == []
    service.exit_requested = True
    control._tick()
    control._tick()

    assert exits == ["live-update"]
    control.shutdown()


def test_dialog_switch_and_confirmed_update(tk_root, tmp_path, monkeypatch):
    service = FakeService(tmp_path)
    control = ui.LiveUpdateControl(tk_root, service, lambda _reason: None, lambda: OLD)
    ran = []
    monkeypatch.setattr(control, "_spawn", lambda target, name: (ran.append(name), target()))
    dialog = control.dialog
    dialog.open()

    dialog._vars["remote"].set(True)
    dialog._toggle_remote()
    assert service.remote is True

    dialog.confirm = lambda *_args: False
    dialog._update()
    assert service.updates == []

    dialog.confirm = lambda *_args: True
    dialog._update()
    assert service.updates == ["desktop"]
    assert control.message.startswith("Restarting to update aaaaaaaaaa -> bbbbbbbbbb")

    control.check()
    assert control.message.startswith("Update available")
    dialog.render()
    assert dialog._vars["message"].get().startswith("Update available")
    dialog.close()
    control.shutdown()


# -- the updater's health marker -----------------------------------------------------------------------------------


def _starting(tmp_path, monkeypatch, *, head_sha=lambda: OLD, pending=True):
    """A control over the real service and store, as at the first start after an update. No Tk is used."""

    store = lu.LiveUpdateStore(tmp_path)
    if pending:
        store.write("intent.json", {"update_id": "u1", "old_sha": OLD, "target_sha": NEW})
    service = LiveUpdateService(
        store=store,
        preflight=lambda _sha: None,
        queue=None,
        busy=lambda: False,
        launch_updater=lambda _launch: None,
        repo_root=tmp_path,
        pid=1,
    )
    monkeypatch.setattr(ui, "_MARKER_RETRY_S", 0.0)
    monkeypatch.setattr(ui, "_RESULT_POLLS", 0)  # the receipt is not under test
    return ui.LiveUpdateControl(None, service, lambda _reason: None, head_sha), store


def _fail_writes(monkeypatch, store, times, then=lambda: None):
    real, attempts = store.write, []

    def write(name, payload):
        attempts.append(name)
        if len(attempts) <= times:
            then()
            raise PermissionError("locked")
        real(name, payload)

    monkeypatch.setattr(store, "write", write)
    return attempts


def test_a_failed_marker_write_is_tried_again(tmp_path, monkeypatch):
    control, store = _starting(tmp_path, monkeypatch)
    attempts = _fail_writes(monkeypatch, store, 1)

    control._collect_previous()

    marker = store.read("started.json")
    assert (marker["update_id"], marker["head_sha"]) == ("u1", OLD)
    assert attempts == ["started.json"] * 3  # failed, written, then the commit added


def test_an_intent_unreadable_once_still_gets_its_marker(tmp_path, monkeypatch):
    control, store = _starting(tmp_path, monkeypatch)
    real, failures = Path.read_text, []

    def read_text(path, *args, **kwargs):
        if path.name == "intent.json" and not failures:
            failures.append(path)
            raise PermissionError("locked")
        return real(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read_text)

    control._collect_previous()

    assert failures and store.read("started.json")["update_id"] == "u1"


def test_a_version_lookup_that_raises_does_not_hold_back_the_marker(tmp_path, monkeypatch):
    def head_sha():
        raise RuntimeError("no git")

    control, store = _starting(tmp_path, monkeypatch, head_sha=head_sha)

    control._collect_previous()

    assert store.read("started.json")["update_id"] == "u1"


def test_without_a_pending_update_there_is_no_marker_and_no_retry(tmp_path, monkeypatch):
    control, store = _starting(tmp_path, monkeypatch, pending=False)
    monkeypatch.setattr(control._stop, "wait", lambda _timeout: pytest.fail("waited to retry"))

    control._collect_previous()

    assert not (tmp_path / "started.json").exists() and control.head == OLD


def test_closing_the_app_ends_the_retries(tmp_path, monkeypatch):
    control, store = _starting(tmp_path, monkeypatch)
    attempts = _fail_writes(monkeypatch, store, 1000, then=control.shutdown)

    control._collect_previous()

    assert attempts == ["started.json"] and store.read("started.json") is None
