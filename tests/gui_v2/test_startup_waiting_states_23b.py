"""AUDIT-23B: each consumer whose scan starts after first paint shows a waiting state, then fills in."""

from __future__ import annotations

from types import SimpleNamespace

from src.app.review_gateway_sync import SyncStatus
from src.gui import review_gateway_dialog as gateway_module
from src.gui.review_gateway_dialog import ReviewGatewayControl
from src.gui.site_connection_dialog import SiteConnectionDialog
from src.gui.widgets.lora_picker_panel import LoRAPickerPanel


def test_deferred_lora_panel_waits_then_scans_once(tk_root) -> None:
    panel = LoRAPickerPanel(tk_root, defer_initial_scan=True)
    assert panel._initial_scan is None  # nothing scheduled on its own
    assert panel.discovery_status.get() == LoRAPickerPanel.WAITING_STATUS
    launches: list[int] = []
    panel._launch_refresh = lambda: launches.append(1)  # type: ignore[method-assign]
    panel.start_initial_scan()
    assert launches == [1]
    assert "Discovering" in panel.discovery_status.get()
    panel._scan_active = False
    panel.start_initial_scan()  # a second call is a no-op
    assert launches == [1]


def test_manual_refresh_replaces_the_deferred_scan(tk_root) -> None:
    panel = LoRAPickerPanel(tk_root, defer_initial_scan=True)
    launches: list[int] = []
    panel._launch_refresh = lambda: launches.append(1)  # type: ignore[method-assign]
    panel.refresh_loras()
    panel._scan_active = False
    panel.start_initial_scan()
    assert launches == [1]


def test_lora_panel_without_deferral_still_schedules_its_scan(tk_root) -> None:
    panel = LoRAPickerPanel(tk_root)
    assert panel._initial_scan is not None
    panel.after_cancel(panel._initial_scan)
    panel._initial_scan = None


class _FakeSync:
    def __init__(self) -> None:
        self.started = 0

    def status(self) -> SyncStatus:
        return SyncStatus(state="idle")

    def start(self) -> None:
        self.started += 1

    devices: tuple = ()

    def phone_address(self) -> str:
        return ""

    def sync_now(self) -> None:
        pass

    def create_pairing(self, label: str = "", **flags) -> str:
        return "ABCD-EFGH"

    def stage_versions(self) -> str:
        return "pair"


def test_deferred_gateway_shows_waiting_then_the_real_status(tk_root) -> None:
    sync = _FakeSync()
    control = ReviewGatewayControl(tk_root, sync, deferred=True)  # type: ignore[arg-type]
    dialog = control.dialog
    dialog.confirm = lambda *_a: False
    dialog.open()
    assert dialog._vars["status"].get() == gateway_module.WAITING_MESSAGE
    dialog.render(sync.status())
    assert dialog._vars["status"].get() == gateway_module.WAITING_MESSAGE
    assert sync.started == 0
    control.start()
    assert sync.started == 1
    assert dialog.waiting_for_startup is False
    dialog.render(sync.status())
    assert dialog._vars["status"].get() == sync.status().message
    dialog._dialog.destroy()


def test_site_default_start_is_idempotent_and_opening_early_starts_it() -> None:
    calls: list[str] = []
    fake = SimpleNamespace(
        _default_started=False,
        _desktop_store=SimpleNamespace(load=lambda: SimpleNamespace(enabled=False)),
        _phone=SimpleNamespace(start=lambda remember: calls.append("phone")),
        _checkout=None,
        _start=lambda: calls.append("start"),
    )
    import src.gui.site_connection_dialog as module

    original = module.register_protocol
    module.register_protocol = lambda _c: None
    try:
        SiteConnectionDialog.start_default(fake)  # type: ignore[arg-type]
        SiteConnectionDialog.start_default(fake)  # type: ignore[arg-type]
    finally:
        module.register_protocol = original
    assert calls == ["phone", "start"]
