"""CODE-HEALTH slice 6: the controller's video actions live in one facade; the controller only forwards.

Each public video method on ``AppController`` hands its exact arguments to ``VideoActions`` and returns what it
returns. Inside the facade, the actions reach each other through the controller, so a test or caller that replaces
one on the controller is still honoured.
"""

from __future__ import annotations

import inspect
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest

from src.controller.app_controller import AppController
from src.controller.app_controller_services.video_actions import VideoActions
from tests.helpers.app_controller_factory import make_test_app_controller

_FACADE = sorted(
    name
    for name, member in vars(VideoActions).items()
    if callable(member) and not name.startswith("_")
)


def _arguments(name: str) -> tuple[tuple[Any, ...], dict[str, Any]]:
    signature = inspect.signature(getattr(AppController, name))
    args: list[Any] = []
    kwargs: dict[str, Any] = {}
    for parameter in list(signature.parameters.values())[1:]:
        marker = f"<{parameter.name}>"
        if parameter.kind is inspect.Parameter.KEYWORD_ONLY:
            kwargs[parameter.name] = marker
        elif parameter.kind is inspect.Parameter.VAR_POSITIONAL:
            args.append(marker)
        elif parameter.kind is not inspect.Parameter.VAR_KEYWORD:
            args.append(marker)
    return tuple(args), kwargs


def test_every_facade_action_has_a_forward_with_the_same_signature() -> None:
    assert len(_FACADE) == 24
    for name in _FACADE:
        assert inspect.signature(getattr(AppController, name)) == inspect.signature(
            getattr(VideoActions, name)
        ), name


@pytest.mark.parametrize("name", _FACADE)
def test_the_forward_passes_its_arguments_and_returns_the_result(name: str) -> None:
    controller = make_test_app_controller()
    facade = Mock(spec=VideoActions)
    getattr(facade, name).return_value = f"result of {name}"
    controller._video_actions = facade
    args, kwargs = _arguments(name)

    assert getattr(controller, name)(*args, **kwargs) == f"result of {name}"
    getattr(facade, name).assert_called_once_with(*args, **kwargs)


def test_inside_the_facade_an_action_replaced_on_the_controller_is_used(tmp_path: Path) -> None:
    image = tmp_path / "frame.png"
    image.write_bytes(b"")
    controller = make_test_app_controller()
    controller.send_image_to_svd = Mock(return_value="routed")
    controller.app_state.history_items = []
    entry = Mock(job_id="job-1")
    controller._get_history_entry_by_job_id = lambda job_id: entry if job_id == "job-1" else None

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(
            "src.controller.app_controller_services.video_actions.history_image_path",
            lambda _entry: str(image),
        )
        assert controller.send_history_job_image_to_svd("job-1") == "routed"

    controller.send_image_to_svd.assert_called_once_with(str(image))


def test_the_moved_bodies_are_gone_from_the_controller() -> None:
    source = inspect.getsource(AppController)
    assert "compile_training_intent" not in source
    assert "project_recent_svd_history" not in source
    assert not hasattr(AppController, "_load_svd_manifest_payload")
