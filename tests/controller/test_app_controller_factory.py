"""CODE-HEALTH slice 1: ``make_test_app_controller`` is the one way tests build an AppController.

Its promise is that the production ``__init__`` runs, so a later slice that moves a method into a collaborator built
there does not break tests that never knew about it. These tests pin that promise and the isolation around it.
"""

from __future__ import annotations

import ast
import inspect
import logging
import tempfile
import textwrap
from pathlib import Path

import pytest

from src.controller.app_controller import AppController
from tests.helpers.app_controller_factory import make_test_app_controller


def _attributes_assigned_by_init() -> set[str]:
    tree = ast.parse(textwrap.dedent(inspect.getsource(AppController.__init__)))
    return {
        node.attr
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        and isinstance(node.ctx, ast.Store)
        and isinstance(node.value, ast.Name)
        and node.value.id == "self"
    }


def test_the_production_constructor_runs_so_every_attribute_it_assigns_exists() -> None:
    controller = make_test_app_controller()

    missing = sorted(
        name for name in _attributes_assigned_by_init() if not hasattr(controller, name)
    )

    assert missing == []


def test_overrides_are_applied_to_the_built_controller() -> None:
    logged: list[str] = []

    controller = make_test_app_controller(pipeline_controller=None, _append_log=logged.append)
    controller._append_log("hello")

    assert controller.pipeline_controller is None
    assert logged == ["hello"]


def test_an_override_for_a_name_the_controller_does_not_have_is_refused() -> None:
    with pytest.raises(AttributeError, match="no_such_attribute"):
        make_test_app_controller(no_such_attribute=True)


def test_no_logging_handler_outlives_the_construction() -> None:
    before = list(logging.getLogger().handlers)

    make_test_app_controller()

    assert logging.getLogger().handlers == before


def test_the_controller_reads_and_writes_only_temporary_folders() -> None:
    controller = make_test_app_controller()
    temp_root = Path(tempfile.gettempdir()).resolve()

    for path in (
        controller._packs_dir,
        controller._config_manager.packs_dir,
        controller._config_manager.presets_dir,
        controller._structured_logger.output_dir,
        controller._last_run_store.path,
    ):
        assert Path(path).resolve().is_relative_to(temp_root), path


def test_two_controllers_do_not_share_a_packs_folder() -> None:
    assert make_test_app_controller()._packs_dir != make_test_app_controller()._packs_dir


def test_building_the_controller_starts_no_pipeline_and_no_worker_runner() -> None:
    controller = make_test_app_controller()

    assert type(controller.job_service.runner).__name__ == "StubRunner"
    with pytest.raises(AssertionError, match="does not run pipelines"):
        controller.pipeline_runner.run_njr(object())
