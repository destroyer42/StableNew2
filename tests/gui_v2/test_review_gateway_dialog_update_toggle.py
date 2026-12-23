"""PHONE-UPDATE-TOGGLE: the "Update on/off" button in Phone review. Tk side only; the sync is a fake."""

from __future__ import annotations

from dataclasses import replace

from src.app.review_gateway_store import Device
from src.app.review_gateway_sync import SyncStatus
from src.gui.review_gateway_dialog import ReviewGatewayDialog

PHONE = "phone-a-0001"


class FakeSync:
    def __init__(self, scopes=("review", "queue"), *, revoked: bool = False) -> None:
        self.device = Device(PHONE, "o1", scopes, "Pixel", "T", "R" if revoked else None, False)
        self.changes: list[tuple[str, bool]] = []
        self.allowed: bool | None = True
        self.extra: dict = {}

    def phone_address(self) -> str:
        return ""

    def status(self) -> SyncStatus:
        return SyncStatus(state="idle", devices=(self.device,), **self.extra)

    def set_update(self, device_id: str, allowed: bool) -> bool:
        self.changes.append((device_id, allowed))
        scopes = [s for s in self.device.scopes if s != "admin"] + (["admin"] if allowed else [])
        self.device = replace(self.device, scopes=tuple(scopes))
        return True

    def remote_update_allowed(self) -> bool | None:
        return self.allowed

    def sync_now(self) -> None:
        pass

    def stage_versions(self) -> str:
        return "pair"

    def set_stage_versions(self, mode: str) -> None:
        pass


def _open(tk_root, sync):
    dialog = ReviewGatewayDialog(tk_root, sync)
    dialog.open()
    asked: list[str] = []
    answers: list[bool] = []
    dialog.confirm = lambda _parent, _title, text: (asked.append(text), answers.pop(0))[1]
    dialog._devices.selection_set(PHONE)
    return dialog, asked, answers


def test_on_asks_first_off_does_not_and_the_access_column_follows(tk_root):
    sync = FakeSync()
    dialog, asked, answers = _open(tk_root, sync)
    try:
        answers += [False, True]
        dialog.toggle_update_selected()  # declined
        assert sync.changes == []
        dialog.toggle_update_selected()
        assert sync.changes == [(PHONE, True)]
        assert "update this PC" in asked[-1] and "switched off" not in asked[-1]
        assert dialog._devices.item(PHONE, "values")[2] == "review, queue, update"

        dialog.toggle_update_selected()  # off: no question
        assert sync.changes[-1] == (PHONE, False) and len(asked) == 2
        assert dialog._devices.item(PHONE, "values")[2] == "review, queue"
    finally:
        dialog.close()


def test_turning_it_on_says_when_allow_remote_update_is_off(tk_root):
    sync = FakeSync()
    sync.allowed = False
    dialog, asked, answers = _open(tk_root, sync)
    try:
        answers.append(True)
        dialog.toggle_update_selected()
        assert "'Allow remote update' is switched off" in asked[0]
        assert sync.changes == [(PHONE, True)]
    finally:
        dialog.close()


def test_a_revoked_phone_is_ignored(tk_root):
    sync = FakeSync(revoked=True)
    dialog, asked, _answers = _open(tk_root, sync)
    try:
        dialog.toggle_update_selected()
        assert sync.changes == [] and asked == []
    finally:
        dialog.close()


def test_the_dialog_says_when_the_gateway_needs_its_update(tk_root):
    sync = FakeSync()
    sync.extra = {"grants_waiting": 1, "gateway_lacks_grants": True}
    dialog, _asked, _answers = _open(tk_root, sync)
    try:
        dialog.refresh_now()
        assert "gateway needs its update" in dialog._vars["grants"].get()
        sync.extra = {"grants_waiting": 1}
        dialog.refresh_now()
        assert "next sync" in dialog._vars["grants"].get()
        sync.extra = {}
        dialog.refresh_now()
        assert dialog._vars["grants"].get() == ""
    finally:
        dialog.close()


def test_a_removed_unknown_phone_is_told_beside_the_waiting_change(tk_root):
    sync = FakeSync()
    dialog, _asked, _answers = _open(tk_root, sync)
    try:
        assert dialog._vars["grants"].get() == ""
        sync.extra = {"unknown_phone_removed_at": "2026-12-22T10:00:00.000Z", "grants_waiting": 1}
        dialog.refresh_now()
        text = dialog._vars["grants"].get()
        assert "not paired from this PC was removed" in text and "2026-12-22T10:00" in text
        assert "on the next sync" in text
    finally:
        dialog.close()
