"""IG-4: the commands behind the Queue panel's batch rows run on the tracked worker, never on Tk."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

from src.app import runtime_stack
from src.app.batch_inbox.controls import ActionResult, BatchSnapshot
from src.controller.app_controller_services.batch_inbox_actions import BatchInboxPanelCommands


class InlineCoordinator:
    """Runs work at once and delivers the callbacks, as the real coordinator does on the UI dispatcher."""

    def __init__(self, *, refuse: Exception | None = None) -> None:
        self.keys: list[str] = []
        self.refuse = refuse

    def submit(self, key: str, work: Any, *, on_result=None, on_error=None, **_kw: Any) -> int:
        if self.refuse is not None:
            raise self.refuse
        self.keys.append(key)
        try:
            result = work()
        except Exception as exc:  # noqa: BLE001
            if on_error:
                on_error(exc)
            return 1
        if on_result:
            on_result(result)
        return 1


class Controller(SimpleNamespace):
    def _append_log(self, message: str) -> None:
        self.logs.append(message)


def make(coordinator: Any = None) -> tuple[Controller, BatchInboxPanelCommands]:
    controller = Controller(
        job_service=object(), _background_tasks=coordinator or InlineCoordinator(), logs=[]
    )
    service = SimpleNamespace(hold_all_enabled=lambda: False, store=SimpleNamespace())
    return controller, BatchInboxPanelCommands(controller, service)


def test_the_commands_say_they_are_available() -> None:
    assert make()[1].available() is True


def test_rows_are_read_on_the_worker_under_one_latest_wins_key(monkeypatch) -> None:
    controller, commands = make()
    snapshot = BatchSnapshot((), False)
    monkeypatch.setattr(commands._controls, "snapshot", lambda: snapshot)
    seen: list[Any] = []

    assert commands.refresh_rows(seen.append) is True
    assert commands.refresh_rows(seen.append) is True

    assert seen == [snapshot, snapshot]
    assert controller._background_tasks.keys == ["batch-inbox-rows", "batch-inbox-rows"]


def test_each_command_has_its_own_key_so_none_supersedes_another(monkeypatch) -> None:
    controller, commands = make()
    calls: list[tuple[str, str | None]] = []
    monkeypatch.setattr(
        commands._controls,
        "run",
        lambda action, batch_id=None: calls.append((action, batch_id)) or ActionResult(True, "ok"),
    )
    seen: list[ActionResult] = []

    commands.run_action("hold", "b1", seen.append)
    commands.run_action("cancel", "b1", seen.append)

    assert calls == [("hold", "b1"), ("cancel", "b1")]
    assert len(set(controller._background_tasks.keys)) == 2
    assert [result.ok for result in seen] == [True, True]


def test_a_failing_read_logs_and_answers_none(monkeypatch) -> None:
    controller, commands = make()

    def boom() -> BatchSnapshot:
        raise RuntimeError("db locked")

    monkeypatch.setattr(commands._controls, "snapshot", boom)
    seen: list[Any] = []

    commands.refresh_rows(seen.append)

    assert seen == [None]
    assert "db locked" in controller.logs[0]


def test_a_failing_command_answers_a_warning(monkeypatch) -> None:
    _controller, commands = make()

    def boom(action: str, batch_id: str | None = None) -> ActionResult:
        raise RuntimeError("x")

    monkeypatch.setattr(commands._controls, "run", boom)
    seen: list[ActionResult] = []

    commands.run_action("hold", "b1", seen.append)

    assert [(r.ok, r.level) for r in seen] == [(False, "warning")]


def test_a_closing_coordinator_means_not_started() -> None:
    controller, commands = make(coordinator=InlineCoordinator(refuse=RuntimeError("closing")))

    assert commands.refresh_rows(lambda _s: None) is False
    assert commands.run_action("hold", "b1") is False
    assert len(controller.logs) == 2


def test_a_shut_down_coordinator_that_declines_is_not_started() -> None:
    class Declines:
        def submit(self, *_a: Any, **_k: Any) -> int:
            return 0

    _controller, commands = make(coordinator=Declines())

    assert commands.refresh_rows(lambda _s: None) is False


def test_starting_the_inbox_attaches_the_panel_commands_and_off_attaches_nothing(
    monkeypatch, tmp_path
) -> None:
    fake = SimpleNamespace(store=SimpleNamespace(root=tmp_path), start=lambda: None)
    monkeypatch.setattr(runtime_stack, "build_batch_inbox_service", lambda app, **kw: fake)
    app = Controller(
        job_service=SimpleNamespace(runner=None), _background_tasks=InlineCoordinator(), logs=[]
    )

    assert runtime_stack.start_batch_inbox(app, config_manager=object()) is fake
    assert isinstance(app.batch_inbox_panel, BatchInboxPanelCommands)

    monkeypatch.setattr(runtime_stack, "build_batch_inbox_service", lambda app, **kw: None)
    off = Controller(job_service=SimpleNamespace(runner=None), logs=[])
    assert runtime_stack.start_batch_inbox(off, config_manager=object()) is None
    assert not hasattr(off, "batch_inbox_panel")
