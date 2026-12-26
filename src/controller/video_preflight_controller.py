"""Read-only workflow readiness on the Video Workflow controller (PR-VID-UX-311).

A mixin so ``VideoWorkflowController`` keeps one surface for the Video Workflow tab while its own module stays small.
It queues nothing and starts or stops no process; the gates live in ``src/video/workflow_preflight.py``.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from functools import partial
from pathlib import Path
from typing import Any

from src.video.rife_runtime import find_rife_executable
from src.video.workflow_preflight import (
    PreflightProbes,
    WorkflowPreflight,
    default_preflight_probes,
    evaluate_workflow_preflight,
)


class VideoPreflightControllerMixin:
    """Requires ``_workflow_registry``, ``_njr_builder`` and ``_preflight_probes`` (a factory, or ``None`` for the app's)."""

    _app_controller: Any
    _workflow_registry: Any
    _njr_builder: Any
    _preflight_probes: Callable[[], PreflightProbes] | None

    def workflow_preflight(
        self, workflow_id: str, workflow_version: str | None = None
    ) -> WorkflowPreflight:
        """Readiness gates for a workflow, answered before anything is queued.

        Safe to call from a worker thread: it reads host RAM, the driver's GPU memory, the configured launch command
        and, when ComfyUI is already serving, its node list."""

        spec = self._workflow_registry.get(workflow_id, workflow_version)
        # The app's own ConfigManager, so the probe reads the settings the app runs on and nothing else.
        probes = self._preflight_probes or partial(
            default_preflight_probes,
            config_manager=getattr(self._app_controller, "_config_manager", None),
        )
        return evaluate_workflow_preflight(spec, probes())

    def check_video_workflow_job(
        self, *, source_image_path: str | Path, form_data: Mapping[str, Any]
    ) -> None:
        """Build the job ``form_data`` would submit and let it go: raises what submitting it would. Nothing is queued."""

        form = {name: value for name, value in form_data.items() if name != "source_lineage"}
        self._njr_builder.build_job(form, self._njr_builder.freeze_inputs(source_image_path, form))

    def rife_available(self) -> bool:
        """Whether RIFE smoothing can run here: the discovery the NJR builder uses at admission."""

        try:
            return find_rife_executable() is not None
        except (OSError, ValueError):  # an unreadable tools folder or a malformed configured path
            return False
