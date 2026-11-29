"""REVIEW-LANES: the desktop's "Phone review: earlier stage versions" setting. Tk side only; the sync is a fake."""

from __future__ import annotations

from src.app.review_gateway_sync import SyncStatus
from src.gui.review_gateway_dialog import STAGE_VERSION_CHOICES, ReviewGatewayDialog


class FakeSync:
    def __init__(self, mode: str = "pair") -> None:
        self.mode = mode
        self.saved: list[str] = []

    def phone_address(self) -> str:
        return ""

    def status(self) -> SyncStatus:
        return SyncStatus(state="idle")

    def sync_now(self) -> None:
        pass

    def stage_versions(self) -> str:
        return self.mode

    def set_stage_versions(self, mode: str) -> None:
        self.saved.append(mode)


def test_the_setting_shows_the_saved_mode_and_saves_a_new_one(tk_root):
    sync = FakeSync("final_only")
    dialog = ReviewGatewayDialog(tk_root, sync)
    dialog.open()
    try:
        assert dialog._stage_versions is not None
        assert dialog._stage_versions.get() == STAGE_VERSION_CHOICES["final_only"]

        dialog._stage_versions.set(STAGE_VERSION_CHOICES["pair"])
        dialog.save_stage_versions()

        assert sync.saved == ["pair"]
    finally:
        dialog.close()
