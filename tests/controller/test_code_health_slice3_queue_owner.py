"""CODE-HEALTH slice 3: the queue commands have one owner, and the run path no longer builds a test-only stage plan."""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from src.controller.app_controller import AppController
from tests.controller.test_queue_commands_characterization_ch3 import _Rig
from tests.helpers.app_controller_factory import make_test_app_controller
from tests.helpers.stage_plan_config import build_stage_plan_config

_SRC = Path(__file__).resolve().parents[2] / "src"

# (AppController command, its PipelineController twin)
_TWINS: list[tuple[str, Callable[[Any], Any], Callable[[Any], Any]]] = [
    ("move up", lambda a: a.move_queue_job_up("j2"), lambda p: p.on_queue_move_up_v2("j2")),
    ("move up v2", lambda a: a.on_queue_move_up_v2("j3"), lambda p: p.on_queue_move_up_v2("j3")),
    ("move down", lambda a: a.move_queue_job_down("j1"), lambda p: p.on_queue_move_down_v2("j1")),
    (
        "to front",
        lambda a: a.move_queue_job_to_front("j3"),
        lambda p: p.on_queue_move_to_front_v2("j3"),
    ),
    (
        "to back",
        lambda a: a.move_queue_job_to_back("j1"),
        lambda p: p.on_queue_move_to_back_v2("j1"),
    ),
    ("no-op move", lambda a: a.move_queue_job_up("j1"), lambda p: p.on_queue_move_up_v2("j1")),
    ("remove", lambda a: a.on_queue_remove_job_v2("j2"), lambda p: p.on_queue_remove_job_v2("j2")),
    ("clear", lambda a: a.on_queue_clear_v2(), lambda p: p.on_queue_clear_v2()),
    ("auto-run off", lambda a: a.on_set_auto_run_v2(False), lambda p: p.on_set_auto_run_v2(False)),
    ("auto-run on", lambda a: a.on_set_auto_run_v2(True), lambda p: p.on_set_auto_run_v2(True)),
    ("pause queue", lambda a: a.on_pause_queue_v2(), lambda p: p.on_pause_queue_v2()),
    ("pause job", lambda a: a.on_pause_current_job(), lambda p: p.on_pause_job_v2()),
]


@pytest.mark.parametrize(
    ("app_command", "owner_command"),
    [pytest.param(app, owner, id=name) for name, app, owner in _TWINS],
)
def test_each_app_command_does_what_its_pipeline_controller_twin_does(
    app_command: Callable[[Any], Any], owner_command: Callable[[Any], Any]
) -> None:
    through_app, direct = _Rig(), _Rig()
    through_app.reset_counts()
    direct.reset_counts()

    app_result = app_command(through_app.controller)
    owner_result = owner_command(direct.controller.pipeline_controller)

    assert app_result == owner_result
    assert through_app.order() == direct.order()
    assert through_app.saved_flags() == direct.saved_flags()
    assert through_app.flag_writes == direct.flag_writes
    assert through_app.queue.is_paused() == direct.queue.is_paused()


def test_the_owner_leaves_the_queue_view_to_the_app_controller() -> None:
    # The AppController manages the queue view, so the owner's own projection must not run underneath it.
    rig = _Rig()
    own_refreshes: list[bool] = []
    rig.controller.pipeline_controller._refresh_app_state_queue = lambda: own_refreshes.append(True)
    rig.reset_counts()

    assert rig.controller.move_queue_job_up("j2") is True
    assert own_refreshes == []
    assert rig.refreshes == 1


def test_a_run_no_longer_builds_a_stage_plan_for_tests() -> None:
    validated: list[dict[str, Any]] = []
    controller = make_test_app_controller()
    controller.pipeline_controller.validate_stage_plan = validated.append
    controller.pipeline_controller.start_pipeline = lambda **_kwargs: True

    assert controller.start_run_v2() is True
    assert validated == []
    assert not hasattr(AppController, "_capture_stage_plan_for_tests")
    assert not hasattr(AppController, "_build_stage_plan_config_for_tests")


def test_no_source_file_refers_to_the_removed_stage_plan_seam() -> None:
    pattern = re.compile(
        r"_capture_stage_plan_for_tests|capture_stage_plan_for_tests|_build_stage_plan_config"
    )
    found = sorted(
        path.relative_to(_SRC).as_posix()
        for path in _SRC.rglob("*.py")
        if pattern.search(path.read_text(encoding="utf-8", errors="replace"))
    )
    assert found == []


def test_the_default_settings_still_make_a_valid_stage_plan() -> None:
    controller = make_test_app_controller()

    plan = controller.pipeline_controller.validate_stage_plan(build_stage_plan_config(controller))

    assert [stage.stage_type for stage in plan.stages] == ["txt2img"]
    assert controller.pipeline_controller.get_last_stage_execution_plan_for_tests() is plan
