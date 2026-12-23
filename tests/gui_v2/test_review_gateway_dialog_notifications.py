"""PHONE-NOTIFY: the notifications line in Phone review. Tk side only; the sync is a fake."""

from __future__ import annotations

from tests.gui_v2.test_review_gateway_dialog_update_toggle import FakeSync, _open


class NotifySync(FakeSync):
    def set_notifications(self, allowed: bool) -> None:
        self.changes.append(("all", allowed))
        self.extra["notify_wanted"] = allowed


def _switch(dialog):
    return next(
        child
        for child in dialog._notify.winfo_children()
        if "Checkbutton" in str(child.winfo_class())
    )


def test_the_line_says_how_many_and_the_switch_is_for_all(tk_root):
    sync = NotifySync()
    dialog, _asked, _answers = _open(tk_root, sync)
    text = dialog._vars["notified"]
    try:
        assert dialog._notify.winfo_manager() == ""  # an older gateway, or not asked yet: nothing

        sync.extra = {"notified_phones": 2}
        dialog.refresh_now()
        assert dialog._notify.winfo_manager() == "pack"
        assert text.get() == "2 phones have notifications turned on."
        assert dialog._notify_on.get() is True

        _switch(dialog).invoke()
        assert sync.changes == [("all", False)]
        dialog.refresh_now()
        assert dialog._notify_on.get() is False and "next sync" in text.get()

        sync.extra = {"notified_phones": 1, "notify_allowed": False}
        dialog.refresh_now()
        assert text.get() == "1 phone has notifications turned on. None are sent while this is off."
        assert dialog._notify_on.get() is False

        sync.extra = {"notified_phones": 0}
        dialog.refresh_now()
        assert text.get().startswith("No phone has") and dialog._notify_on.get() is True
    finally:
        dialog.close()
