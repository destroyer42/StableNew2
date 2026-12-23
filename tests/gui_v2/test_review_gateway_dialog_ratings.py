"""RATING-LOOP-2: what the PC's phone window says about rated sets still at the gateway. The sync is a fake."""

from __future__ import annotations

import pytest

from src.app.review_gateway_sync import SyncStatus
from src.gui.review_gateway_dialog import ReviewGatewayDialog
from tests.gui_v2.test_review_gateway_dialog_admin import FakeSync


@pytest.mark.parametrize(
    ("status", "text"),
    [
        (SyncStatus(state="idle"), ""),  # an older gateway does not say: the window looks as before
        (
            SyncStatus(state="idle", ratings_waiting=0),
            "Rated sets from phones: none waiting at the gateway; last one applied never.",
        ),
        (
            SyncStatus(state="idle", ratings_waiting=3, ratings_applied_at="2026-12-22T10:00:00Z"),
            "Rated sets from phones: 3 waiting at the gateway; last one applied 2026-12-22T10:00:00Z.",
        ),
    ],
)
def test_the_window_says_how_many_rated_sets_wait(tk_root, status: SyncStatus, text: str) -> None:
    dialog = ReviewGatewayDialog(tk_root, FakeSync())
    dialog.open()
    try:
        dialog.render(status)
        assert dialog._vars["ratings"].get() == text
    finally:
        dialog.close()
