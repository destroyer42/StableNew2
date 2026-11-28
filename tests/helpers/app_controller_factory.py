"""The one way tests build an ``AppController`` (CODE-HEALTH slice 1).

``AppController.__new__`` skips ``__init__``, so a half-built controller breaks as soon as a method moves into a
collaborator that ``__init__`` builds. ``make_test_app_controller`` runs the real constructor against stand-ins that
never touch the host: no window, no worker thread, a stub queue runner, temporary folders and no WebUI client.
Whatever a test wants to fake, it passes as a keyword; it is set on the built controller.

A test about construction itself (wiring, startup gates, hooks) still calls ``AppController(...)`` directly.
"""

from __future__ import annotations

import atexit
import logging
import shutil
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from src.controller.app_controller import AppController
from src.pipeline.last_run_store_v2_5 import LastRunStoreV2_5
from src.utils.config import ConfigManager
from src.utils.logger import StructuredLogger
from tests.helpers.job_service_di_test_helpers import make_stubbed_job_service


class _NoPipelineRunner:
    """Constructor stand-in: a test that wants to run something must supply its own runner."""

    def run_njr(self, *_args: Any, **_kwargs: Any) -> Any:
        raise AssertionError(
            "make_test_app_controller does not run pipelines; pass your own pipeline_runner"
        )


def _temporary_root() -> Path:
    root = Path(tempfile.mkdtemp(prefix="stablenew-test-controller-"))
    atexit.register(shutil.rmtree, root, ignore_errors=True)
    return root


def make_test_app_controller(**attributes: Any) -> AppController:
    """Return a fully initialised ``AppController`` with ``attributes`` set on it after construction.

    A name the built controller does not have is refused, so an override cannot silently outlive the member it faked.
    """

    root = _temporary_root()
    config_manager = ConfigManager(
        presets_dir=root / "presets",
        packs_dir=root / "packs",
        global_prompt_dir=root / "global_prompts",
        settings_dir=root / "settings",
    )
    root_logger = logging.getLogger()
    handlers_before = list(root_logger.handlers)
    try:
        controller = AppController(
            None,
            pipeline_runner=_NoPipelineRunner(),
            threaded=False,
            packs_dir=root / "packs",
            api_client=SimpleNamespace(),
            structured_logger=StructuredLogger(output_dir=str(root / "output")),
            config_manager=config_manager,
            job_service=make_stubbed_job_service(),
        )
    finally:
        # The constructor hangs its log handlers on the root logger; left there, every later test's records pass
        # through every earlier controller.
        for handler in root_logger.handlers[:]:
            if handler not in handlers_before:
                root_logger.removeHandler(handler)
                handler.close()
    controller._last_run_store = LastRunStoreV2_5(root / "last_run_v2_5.json")

    unknown = sorted(name for name in attributes if not hasattr(controller, name))
    if unknown:
        raise AttributeError(f"AppController has no attribute(s): {', '.join(unknown)}")
    for name, value in attributes.items():
        setattr(controller, name, value)
    return controller


__all__ = ["make_test_app_controller"]
