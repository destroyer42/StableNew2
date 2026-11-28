from __future__ import annotations

from types import SimpleNamespace

from tests.helpers.app_controller_factory import make_test_app_controller


class _FakeTracePanel:
    def __init__(self) -> None:
        self.scheduled = 0
        self.refreshed = 0

    def schedule_refresh_soon(self, delay_ms: int = 125) -> None:
        self.scheduled += 1

    def refresh(self) -> None:
        self.refreshed += 1


def test_append_log_schedules_trace_refresh_without_forcing_refresh() -> None:
    controller = (
        make_test_app_controller()
    )  # its log projection is bound to the app_state it was built with
    trace_panel = _FakeTracePanel()
    controller.main_window = SimpleNamespace(
        log_trace_panel_v2=trace_panel,
    )

    controller._append_log("hello trace")

    assert controller.app_state.operator_log == ["hello trace"]
    assert trace_panel.scheduled == 1
    assert trace_panel.refreshed == 0
